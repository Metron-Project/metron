"""Collect live (post-moderated) changes into changesets for review.

Every history record written during a website edit is offered to ``track_record`` (from
the ``post_create_historical_record`` signal). If the editor's changes to that model are
reviewed after going live, the record is added to the editor's open live ``ChangeSet``
for the root object the edit was made through: an issue's credits and variants, and any
object's attributions, are reviewed with that object.

Records an edit writes on other objects go into the same changeset, so it can be reverted
as a whole:

- the other side of a link (``M2MHistoricalRecords._record_on`` marks the record with
  ``_history_cause``), e.g. the reprinted issue when a reprint link is added, or each
  issue a deleted character is unlinked from;
- the deletions a root object's delete cascades to, e.g. a deleted creator's credits.
"""

from dataclasses import dataclass, field

from django.apps import apps
from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.db import IntegrityError, transaction
from django.db.models import F, Func, JSONField, QuerySet, Value
from django.utils import timezone
from simple_history.models import HistoricalRecords

from moderation import conf
from moderation.context import changesets_suppressed
from moderation.models import ChangeSet
from moderation.services import ROOT_MODELS, EditMode, edit_mode, is_high_impact

#: Child models reviewed with their root object: ``label -> (fk_name, label_field)``.
#: ``fk_name`` is the ForeignKey (or GenericForeignKey) to the root object, and
#: ``label_field`` names the field that identifies a child in a diff (see
#: ``comicsdb.history_diff``).
CHILD_MODELS = {
    "comicsdb.credits": ("issue", "creator"),
    "comicsdb.variant": ("issue", "name"),
    "comicsdb.attribution": ("content_object", "source"),
}


def is_root_model(model):
    return model._meta.label_lower in ROOT_MODELS


def related_histories(model):
    """``comicsdb.history_diff`` entries for the children reviewed with ``model``."""
    entries = []
    for label, (fk_name, label_field) in CHILD_MODELS.items():
        child_model = apps.get_model(label)
        field = child_model._meta.get_field(fk_name)
        # A GenericForeignKey can point at any root model; a ForeignKey at one.
        if getattr(field, "related_model", None) in (None, model):
            entries.append((child_model, fk_name, label_field))
    return entries


def root_of(obj):
    """Return ``(model, pk)`` of the root object ``obj`` belongs to, or ``None``.

    ``obj`` is a model instance or a history record of one.
    """
    model = getattr(obj, "instance_type", None) or type(obj)
    label = model._meta.label_lower
    if label in ROOT_MODELS:
        return model, getattr(obj, model._meta.pk.attname)
    if label not in CHILD_MODELS:
        return None
    fk_name, _label_field = CHILD_MODELS[label]
    field = model._meta.get_field(fk_name)
    if hasattr(field, "ct_field"):  # A GenericForeignKey.
        content_type_id = getattr(obj, f"{field.ct_field}_id")
        root_model = ContentType.objects.get_for_id(content_type_id).model_class()
        if root_model is None or not is_root_model(root_model):
            return None
        return root_model, getattr(obj, field.fk_field)
    return field.related_model, getattr(obj, field.attname)


def _current_request():
    return getattr(HistoricalRecords.context, "request", None)


def is_api_request(request):
    match = getattr(request, "resolver_match", None)
    if match is not None:
        return "api" in match.namespaces
    return request.path_info.startswith("/api/")


def history_ref(record):
    """How a changeset stores a reference to ``record``: ``[history model label, id]``."""
    return [record._meta.label_lower, record.history_id]


@dataclass
class _RequestState:
    """What live-change tracking keeps for one request (on the request object)."""

    #: Root objects whose delete is running, as ``(model, pk)``.
    deleting: set = field(default_factory=set)
    #: Those the delete was called on (its ``origin``), not cascaded to.
    origins: set = field(default_factory=set)
    #: For each root object of the delete, the root objects it points at:
    #: ``key -> [keys]``. Unlike ``deleting``, kept until the delete ends.
    parents: dict = field(default_factory=dict)
    #: The connection's savepoints when the delete began (see ``_deleting``).
    savepoints: list = field(default_factory=list)
    #: Refs held back while a delete runs, written when it ends (see ``_flush``):
    #: ``(user pk, root model, root pk) -> [user, base date, refs]``.
    pending: dict = field(default_factory=dict)
    #: ``edit_mode`` results: ``(user pk, model) -> EditMode``.
    modes: dict = field(default_factory=dict)


def _state(request):
    state = getattr(request, "_moderation_live", None)
    if state is None:
        state = request._moderation_live = _RequestState()
    return state


def _deleting(state):
    """The roots whose delete is running, after forgetting a delete that failed part-way.

    Django runs a delete inside ``transaction.atomic(savepoint=False)``. If it fails, its
    roots never get their ``post_delete``, but its transaction (or the savepoint it ran
    in) has been rolled back, taking the records held back for it: so a delete is over
    once the connection has left the atomic block, or a savepoint it ran in, or must roll
    back.
    """
    if state.deleting:
        connection = transaction.get_connection()
        running = (
            connection.in_atomic_block
            and not connection.needs_rollback
            and connection.savepoint_ids[: len(state.savepoints)] == state.savepoints
        )
        if not running:
            _end_delete(state)
            state.pending.clear()
    return state.deleting


#: Edit modes whose edits are queued in a live changeset. The edit forms hold a held
#: contributor's creates and edits (``moderation.held``) and the website refuses the
#: shortcuts that would save them at once (``held.direct_edit_refusal``), but anything
#: else that saves in held mode on the website (the Django admin, a delete, which can't
#: be held) goes live, so it is queued for review like a live edit. Approving a held
#: change saves under ``suppress_changesets``, so its replay isn't queued.
QUEUED_MODES = frozenset({EditMode.LIVE_REVIEWED, EditMode.HELD})


def _end_delete(state):
    state.deleting.clear()
    state.origins.clear()
    state.parents.clear()


def _edit_mode(request, user, model):
    """``edit_mode``, kept for the rest of the request once its first record is written.

    Looked up afresh then, not taken from the request's ``Permissions``: whether an edit
    is reviewed is a decision, made with the tier the editor has when it is saved, not
    one read earlier in the request (e.g. before a flag demoted them).
    """
    state = _state(request)
    key = (user.pk, model)
    if key not in state.modes:
        state.modes[key] = edit_mode(user, model)
    return state.modes[key]


def _queued_request():
    """The current request, if its edits may be queued: moderation is on, the review
    system isn't making them (``suppress_changesets``), and it is a website request, not
    an API request or none at all (a management command).
    """
    if not conf.enabled() or changesets_suppressed():
        return None
    request = _current_request()
    if request is None or is_api_request(request):
        return None
    return request


def _is_queued(request, user, root_model):
    """Whether ``user``'s edits to ``root_model`` objects in ``request`` are queued."""
    if user is None or not user.is_authenticated:
        return False
    return _edit_mode(request, user, root_model) in QUEUED_MODES


def _target(record, root=None):
    """``(state, user, (root model, root pk))`` for a record that needs review, or
    ``None`` (see ``track_record``).
    """
    request = _queued_request()
    if request is None:
        return None
    user = record.history_user
    root = root or root_of(record)
    if root is None or root[1] is None or not _is_queued(request, user, root[0]):
        return None
    return _state(request), user, root


def track_record(record, root=None):
    """Add ``record`` to its editor's open live changeset, if the change needs review.

    Args:
        record: A history record.
        root: The root object the edit was made through, as ``(model, pk)``, when it
            isn't the one ``record`` belongs to (see the module docstring).

    Skipped unless moderation is on, the write is part of a website request (not an API
    request or a management command), the review system isn't making it
    (``suppress_changesets``), and the editor's edits to the root object's model are
    reviewed (``QUEUED_MODES``). Trusted edits aren't reviewed.

    While a root object's delete runs, which can write thousands of records (e.g. on each
    issue a deleted character is unlinked from), the refs are held back and written once
    per changeset when the delete ends.
    """
    target = _target(record, root)
    if target is None:
        return
    state, user, (root_model, root_pk) = target
    if _deleting(state):
        entry = state.pending.setdefault(
            (user.pk, root_model, root_pk), [user, record.history_date, []]
        )
        entry[2].append(history_ref(record))
        return
    _append(user, root_model, root_pk, record.history_date, [history_ref(record)])


def track_records(records):
    """``track_record`` for many records at once (e.g. bulk-created ones), writing each
    changeset once.
    """
    grouped = {}
    for record in records:
        target = _target(record)
        if target is None:
            continue
        _unused, user, (root_model, root_pk) = target
        entry = grouped.setdefault((user.pk, root_model, root_pk), [user, record.history_date, []])
        entry[2].append(history_ref(record))
    for (_user_pk, root_model, root_pk), (user, base_date, refs) in grouped.items():
        _append(user, root_model, root_pk, base_date, refs)


def is_reviewed_edit(instance, origin=None):
    """Whether an edit of ``instance`` now is reviewed after going live, so the files it
    replaces or deletes must be kept until it is reviewed (a revert puts them back).
    Registered in ``comicsdb.files.KEEP_REPLACED_FILES``.

    Decided as ``track_record`` decides whether the edit's history record is queued, so
    a file is kept only when a changeset will refer to it (and ``moderation.files``
    cleans it up once the changeset is decided): by the user the record is written
    under, and not when the save writes no history.

    Args:
        origin: For a deletion, what ``delete()`` was called on (``pre_delete``'s
            ``origin``). The deletion of an object it cascades to is queued with the
            origin (``_deleted_root``), so it is the origin's model whose edits decide,
            e.g. a deleted series' issue covers are kept if series edits are reviewed.
    """
    request = _queued_request()
    if request is None or not _writes_history(instance):
        return False
    root = root_of(instance)
    if root is None or root[1] is None:
        return False
    root_model = root[0]
    origin_model = origin.model if isinstance(origin, QuerySet) else type(origin)
    if origin is not None and is_root_model(origin_model):
        root_model = origin_model
    return _is_queued(request, _history_user(instance, request), root_model)


def _writes_history(instance):
    """Whether saving or deleting ``instance`` writes a history record."""
    return getattr(settings, "SIMPLE_HISTORY_ENABLED", True) and not hasattr(
        instance, "skip_history_when_saving"
    )


def _history_user(instance, request):
    """The user an edit of ``instance`` is recorded under, as
    ``HistoricalRecords.get_history_user`` picks it.
    """
    try:
        return instance._history_user
    except AttributeError:
        return getattr(request, "user", None)


class _JSONBConcat(Func):
    """``a || b`` on jsonb: the array ``a`` with the elements of the array ``b`` added.

    Parenthesized, so it keeps its meaning inside a larger expression.
    """

    template = "(%(expressions)s)"
    arg_joiner = " || "
    output_field = JSONField()


#: The constraint opening a second open live changeset for the same object fails.
OPEN_LIVE_CONSTRAINT = "one_open_live_change_per_contributor_object"

#: How many times ``_append`` tries to append, or open a changeset, when other requests
#: keep opening and deciding it in between.
_APPEND_ATTEMPTS = 3


def violated_constraint(exc):
    """The name of the constraint an ``IntegrityError`` reports, or ``None``."""
    diag = getattr(exc.__cause__, "diag", None)
    return getattr(diag, "constraint_name", None)


def _append(user, root_model, root_pk, base_date, refs):
    """Add ``refs`` to ``user``'s open live changeset for the root object, opening one if
    there is none.

    Appended in the database, in one ``UPDATE`` that sends only the new refs: an edit
    writes a record per object it saves, so reading and rewriting the whole list for
    each would cost two queries and a growing write per record. The ``UPDATE`` locks the
    row itself, so records written at the same time (or a review in progress) don't lose
    each other's refs: under READ COMMITTED it waits for the other transaction and then
    appends to the list it committed. If a review decided the changeset meanwhile, the
    row no longer matches, and a new changeset is opened, as for a first edit.

    If another request opens the changeset between the ``UPDATE`` finding none and the
    insert, the insert fails on ``OPEN_LIVE_CONSTRAINT`` and the ``UPDATE`` is tried
    again; if a review decides it before that, a new one is opened again. Any other
    integrity error is raised: the refs must never be dropped, or the edit would stay
    live without ever being reviewed.

    Raises:
        IntegrityError: The changeset can't be opened, or other requests kept opening
            and deciding it for ``_APPEND_ATTEMPTS`` tries.
    """
    lookup = {
        "contributor": user,
        "content_type": ContentType.objects.get_for_model(root_model),
        "object_id": root_pk,
        "mode": ChangeSet.Mode.LIVE,
        "status": ChangeSet.Status.PENDING,
    }
    open_changeset = ChangeSet.objects.filter(**lookup)
    append = {
        "history_refs": _JSONBConcat(F("history_refs"), Value(refs, output_field=JSONField())),
        # update() doesn't set auto_now fields.
        "modified": timezone.now(),
    }
    for attempt in range(_APPEND_ATTEMPTS):
        if open_changeset.update(**append):
            return
        try:
            # A savepoint, so a failed insert leaves the edit's transaction usable.
            with transaction.atomic():
                ChangeSet.objects.create(
                    **lookup,
                    high_impact=is_high_impact(root_model),
                    base_date=base_date,
                    history_refs=refs,
                )
        except IntegrityError as exc:
            if violated_constraint(exc) != OPEN_LIVE_CONSTRAINT or attempt == _APPEND_ATTEMPTS - 1:
                raise
            # Another request opened it first: append to that one.
            continue
        return


def _flush(state):
    pending, state.pending = state.pending, {}
    for (_user_pk, root_model, root_pk), (user, base_date, refs) in pending.items():
        _append(user, root_model, root_pk, base_date, refs)


def _owner(key, state, seen=()):
    """The root object a cascaded deletion of the root object ``key`` is reviewed with:
    the one the delete was called on that it belongs to (a deleted series' issues go
    with the series), or ``None`` if it leads to none.
    """
    if key in state.origins:
        return key
    for parent in state.parents.get(key, ()):
        if (
            parent in state.parents
            and parent not in seen
            and (owner := _owner(parent, state, (*seen, key))) is not None
        ):
            return owner
    return None


def _deleted_root(record, state):
    """The root object a deletion during a delete belongs to.

    First the root being deleted it belongs to: its own root if that is being deleted
    too, else one it points at (a deleted creator's credit), else its own. A root that
    was itself only cascaded to (an issue of a deleted series) is then reviewed with the
    object the delete was called on, so the whole delete is one changeset, reverted as
    one.
    """
    deleting = state.deleting
    root = root_of(record)
    if root not in deleting:
        model = record.instance_type
        for model_field in model._meta.concrete_fields:
            if model_field.many_to_one:
                key = (model_field.related_model, getattr(record, model_field.attname))
                if key in deleting:
                    root = key
                    break
    # ``parents``, not ``deleting``: it keeps every root of the delete until it ends,
    # while ``root_post_delete`` drops each from ``deleting`` as its rows go.
    if root in state.parents:
        return _owner(root, state) or root
    return root


def record_live_change(sender, instance, history_instance, **kwargs):
    """``post_create_historical_record`` receiver: queue the record for review."""
    if not conf.enabled():
        # Nothing is queued (see _queued_request): no need to track the request's deletes.
        return
    root = None
    request = _current_request()
    deleting = request is not None and _deleting(state := _state(request))
    if (cause := getattr(instance, "_history_cause", None)) is not None:
        root = root_of(cause)
        if root is None:
            return
        # Caused by an object a delete cascaded to (e.g. the reprint link a deleted
        # series' issue had to an issue elsewhere): reviewed with the delete's origin.
        if deleting and root in state.parents:
            root = _owner(root, state) or root
    elif history_instance.history_type == "-" and deleting:
        root = _deleted_root(history_instance, state)
    track_record(history_instance, root)


def root_pre_delete(sender, instance, origin=None, **kwargs):
    """``pre_delete`` receiver: note a root object whose delete is starting, so the
    deletions it cascades to are reviewed with it.

    Django sends every ``pre_delete`` of a delete before any row goes, so all the roots a
    queryset delete removes are known before the first cascaded deletion is recorded.
    ``origin`` is what ``delete()`` was called on: that object, or each object of a
    queryset's model, gets a changeset; the roots its delete cascades to (a series'
    issues) are reviewed with it.
    """
    request = _current_request()
    model = type(instance)
    if request is None or not is_root_model(model):
        return
    state = _state(request)
    if not _deleting(state):
        state.pending.clear()
        state.savepoints = list(transaction.get_connection().savepoint_ids)
    key = (model, instance.pk)
    state.deleting.add(key)
    if (
        origin is None  # Not sent by a delete: on its own.
        or (isinstance(origin, QuerySet) and origin.model is model)
        or (type(origin) is model and origin.pk == instance.pk)
    ):
        state.origins.add(key)
    state.parents[key] = [
        (model_field.related_model, getattr(instance, model_field.attname))
        for model_field in model._meta.concrete_fields
        if model_field.many_to_one and is_root_model(model_field.related_model)
    ]


def root_post_delete(sender, instance, **kwargs):
    """``post_delete`` receiver: a root object noted by ``root_pre_delete`` is gone.

    Django sends ``post_delete`` model by model, dependent models first, so a root's
    comes after the deletions it cascaded to. When the last root is gone, the refs held
    back during the delete are written.
    """
    request = _current_request()
    if request is None:
        return
    state = _state(request)
    key = (type(instance), instance.pk)
    if key not in state.deleting:
        return
    state.deleting.discard(key)
    if not state.deleting:
        _end_delete(state)
        _flush(state)

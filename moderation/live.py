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
from django.contrib.contenttypes.models import ContentType
from django.db import IntegrityError, transaction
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


def _edit_mode(state, user, model):
    key = (user.pk, model)
    if key not in state.modes:
        state.modes[key] = edit_mode(user, model)
    return state.modes[key]


def track_record(record, root=None):
    """Add ``record`` to its editor's open live changeset, if the change needs review.

    Args:
        record: A history record.
        root: The root object the edit was made through, as ``(model, pk)``, when it
            isn't the one ``record`` belongs to (see the module docstring).

    Skipped unless moderation is on, the write is part of a website request (not an API
    request or a management command), the review system isn't making it
    (``suppress_changesets``), and the editor's edits to the root object's model are
    reviewed after going live (``EditMode.LIVE_REVIEWED``). Held edits are handled when
    they are submitted, and trusted ones aren't reviewed.

    While a root object's delete runs, which can write thousands of records (e.g. on each
    issue a deleted character is unlinked from), the refs are held back and written once
    per changeset when the delete ends.
    """
    if not conf.enabled() or changesets_suppressed():
        return
    request = _current_request()
    if request is None or is_api_request(request):
        return
    user = record.history_user
    if user is None or not user.is_authenticated:
        return
    root = root or root_of(record)
    if root is None:
        return
    root_model, root_pk = root
    state = _state(request)
    if root_pk is None or _edit_mode(state, user, root_model) != EditMode.LIVE_REVIEWED:
        return
    if state.deleting:
        entry = state.pending.setdefault(
            (user.pk, root_model, root_pk), [user, record.history_date, []]
        )
        entry[2].append(history_ref(record))
        return
    _append(user, root_model, root_pk, record.history_date, [history_ref(record)])


def _append(user, root_model, root_pk, base_date, refs):
    """Add ``refs`` to ``user``'s open live changeset for the root object, opening one if
    there is none.
    """
    lookup = {
        "contributor": user,
        "content_type": ContentType.objects.get_for_model(root_model),
        "object_id": root_pk,
        "mode": ChangeSet.Mode.LIVE,
        "status": ChangeSet.Status.PENDING,
    }
    # A transaction of its own when the edit isn't in one (e.g. a lone m2m add): the row
    # lock below needs one.
    with transaction.atomic():
        # Locked, so records written at the same time (or a review in progress) don't
        # lose each other's updates.
        changeset = ChangeSet.objects.select_for_update().filter(**lookup).first()
        if changeset is None:
            try:
                with transaction.atomic():
                    changeset = ChangeSet.objects.create(
                        **lookup, high_impact=is_high_impact(root_model), base_date=base_date
                    )
            except IntegrityError:
                # Another request opened it first (one_open_live_change_per_contributor_object).
                changeset = ChangeSet.objects.select_for_update().get(**lookup)
        changeset.history_refs.extend(refs)
        changeset.save(update_fields=["history_refs", "modified"])


def _flush(state):
    pending, state.pending = state.pending, {}
    for (_user_pk, root_model, root_pk), (user, base_date, refs) in pending.items():
        _append(user, root_model, root_pk, base_date, refs)


def _deleted_root(record, deleting):
    """The root object a deletion during a delete belongs to: its own root if that is
    being deleted too, else a root being deleted it points at (a deleted creator's
    credit), else its own.
    """
    natural = root_of(record)
    if natural in deleting:
        return natural
    model = record.instance_type
    for model_field in model._meta.concrete_fields:
        if model_field.many_to_one:
            key = (model_field.related_model, getattr(record, model_field.attname))
            if key in deleting:
                return key
    return natural


def record_live_change(sender, instance, history_instance, **kwargs):
    """``post_create_historical_record`` receiver: queue the record for review."""
    root = None
    if (cause := getattr(instance, "_history_cause", None)) is not None:
        root = root_of(cause)
        if root is None:
            return
    elif (
        history_instance.history_type == "-"
        and (request := _current_request()) is not None
        and (deleting := _state(request).deleting)
    ):
        root = _deleted_root(history_instance, deleting)
    track_record(history_instance, root)


def root_pre_delete(sender, instance, **kwargs):
    """``pre_delete`` receiver: note a root object whose delete is starting, so the
    deletions it cascades to are reviewed with it.

    Django sends every ``pre_delete`` of a delete before any row goes, so all the roots a
    queryset delete removes are known before the first cascaded deletion is recorded.
    """
    request = _current_request()
    if request is None or not is_root_model(type(instance)):
        return
    state = _state(request)
    if not state.deleting:
        # Anything left from a delete that failed part-way was rolled back with it.
        state.pending.clear()
    state.deleting.add((type(instance), instance.pk))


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
        _flush(state)

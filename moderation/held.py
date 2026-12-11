"""Held changes: creates and edits saved only once a reviewer approves them.

When a contributor's edit is held (``services.edit_mode`` returns ``EditMode.HELD``),
the create or update view validates the form and formsets as usual, then ``submit``
stores the submitted POST data as a held ``ChangeSet``'s payload, and its uploaded files
in the pending storage, instead of saving anything.

Approving it (``review.approve``) rebuilds the same view's forms from that data
(``moderation.handlers``) and saves them on the contributor's behalf (``apply``). The
history records the replay writes are kept in the changeset's ``history_refs``, as a
live changeset's are, so it is scored, shown and reported on the same way afterwards.
"""

import mimetypes
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from functools import cache, partial
from io import BytesIO
from pathlib import PurePosixPath

from django import forms
from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core import signing
from django.core.exceptions import NON_FIELD_ERRORS
from django.core.files.storage import storages
from django.core.files.uploadedfile import SimpleUploadedFile, UploadedFile
from django.db import IntegrityError, connection, transaction
from django.db.models import Model
from django.db.models.fields.files import FieldFile
from django.http import QueryDict
from django.urls import reverse
from django.utils.datastructures import MultiValueDict
from django.utils.text import capfirst
from django.utils.translation import gettext as _, gettext_lazy
from PIL import Image

from comicsdb.external_links import external_url
from moderation import conf, handlers, live
from moderation.context import suppress_changesets
from moderation.models import ChangeSet
from moderation.services import EditMode, is_high_impact

#: Where a held change's uploaded files wait, in the pending storage: ``<dir>/<id>/``.
PENDING_DIR = "moderation/pending"

#: The edit form's hidden field holding when the object had last been edited when the
#: form was opened (signed: see ``loaded_base``).
BASE_FIELD = "moderation_base"

#: POST data that isn't part of the change.
IGNORED_DATA = frozenset({"csrfmiddlewaretoken", BASE_FIELD})

#: ``signing`` salt of ``BASE_FIELD``'s value.
_BASE_SALT = "moderation.held.base"

#: The constraint a second held change to the same object fails.
_ONE_PENDING_CONSTRAINT = "one_pending_held_change_per_object"


#: Why a stale held change can't be approved (see ``is_stale``), for the reviewer and the
#: contributor alike.
STALE_MESSAGE = gettext_lazy(
    "It has been edited since this change was submitted, so it can't be approved."
)

#: Why a held change whose object has been deleted can't be approved.
DELETED_MESSAGE = gettext_lazy("What this change edits has been deleted.")


class PendingChangeError(Exception):
    """The object already has a change waiting for review."""


class EditedSinceLoadedError(Exception):
    """The object was edited after the contributor opened its edit form."""


class DuplicateChangeError(Exception):
    """The contributor already has the same held create waiting (``changeset``)."""

    def __init__(self, changeset):
        super().__init__(changeset)
        self.changeset = changeset


class FormOutOfDateError(Exception):
    """The edit form didn't say when it was opened (``BASE_FIELD``), or not validly."""


class HeldChangeError(Exception):
    """A held change can't be applied; the message says why, for the reviewer."""


def pending_storage():
    """The storage a held change's uploads wait in (``settings.MODERATION_PENDING_STORAGE``,
    a ``STORAGES`` alias). Private in production: they aren't public until approved.
    """
    return storages[getattr(settings, "MODERATION_PENDING_STORAGE", "default")]


def change_reason(changeset):
    return f"Approved in review #{changeset.pk}"


def is_held(user_permissions, model):
    """Whether the creates and edits of ``model`` objects by the user of
    ``user_permissions`` (a ``moderation.permissions.Permissions``) are held for approval.
    """
    return user_permissions.edit_mode(model) == EditMode.HELD


def pending_change(obj):
    """The held change waiting for review on ``obj``, or ``None``."""
    if obj is None or obj.pk is None:
        return None
    return ChangeSet.objects.filter(
        content_type=ContentType.objects.get_for_model(obj),
        object_id=obj.pk,
        mode=ChangeSet.Mode.HELD,
        status=ChangeSet.Status.PENDING,
    ).first()


def pending_change_for(permissions, obj):
    """The held change waiting for review on ``obj``, or ``None`` (always, while
    moderation is off), with ``viewable`` set to whether the user of ``permissions`` (a
    ``moderation.permissions.Permissions``, or ``None`` for nobody) may open it.
    """
    if not conf.enabled():
        return None
    changeset = pending_change(obj)
    if changeset is not None:
        changeset.viewable = permissions is not None and permissions.can_view(changeset)
    return changeset


#: ``direct_edit_refusal``'s ``pending`` when the caller hasn't looked it up.
_UNKNOWN = object()


def direct_edit_refusal(user_permissions, obj, pending=_UNKNOWN):
    """Why the user of ``user_permissions`` (a ``moderation.permissions.Permissions``)
    can't change ``obj`` outside its edit form (duplicating an issue's credits, syncing
    it from its reprints), or ``None`` if they can.

    Those shortcuts save at once, so they are refused for contributors whose edits are
    held, and for an object with a held change waiting, which approving it would
    overwrite. Nothing is refused while moderation is off.

    ``pending`` is ``obj``'s held change waiting for review (or ``None``), if the caller
    has already looked it up (``pending_change_for``).
    """
    if not conf.enabled():
        return None
    if pending is _UNKNOWN:
        pending = pending_change(obj)
    if pending is not None:
        return _("This has a change waiting for review. Try again once it has been reviewed.")
    if is_held(user_permissions, type(obj)):
        return _("Your edits are reviewed before they go live, so use the edit form instead.")
    return None


# Submitting.


def _uploads(form):
    """``{data name: uploaded file}`` for the files submitted with ``form``."""
    uploads = {}
    for name, form_field in form.fields.items():
        if not isinstance(form_field, forms.FileField):
            continue
        value = getattr(form, "cleaned_data", {}).get(name)
        if isinstance(value, UploadedFile):
            uploads[form.add_prefix(name)] = value
    return uploads


def _all_forms(form, formsets):
    yield form
    for formset in formsets.values():
        yield from formset.forms


def _payload(data, uploads):
    """The POST data to store: without the CSRF token, nor the tokens of uploads (heggra's
    ``<name>-token``), which expire: their files are stored instead.
    """
    skipped = IGNORED_DATA | {f"{name}-token" for name in uploads}
    return {name: data.getlist(name) for name in data if name not in skipped}


def _store_files(changeset, uploads, stored):
    """Save ``uploads`` to the pending storage, adding each one's path to ``stored`` as it
    is saved, so the caller can delete them if a later one fails.
    """
    storage = pending_storage()
    for name, upload in uploads.items():
        filename = PurePosixPath(upload.name).name
        upload.seek(0)
        stored[name] = storage.save(f"{PENDING_DIR}/{changeset.pk}/{name}/{filename}", upload)


def sign_base(obj):
    """``BASE_FIELD``'s value for ``obj``'s edit form: when it was last edited, signed,
    so a contributor can't move it forward to hide an edit from ``is_stale``.

    Read with ``obj``'s row share-locked, so an edit still being saved (which holds it
    locked for update, ``lock_object``) is committed first. A history record's date is
    when it was written, not committed: read without the lock, an edit committed later
    could carry a date before the base, and never count as an edit since. A share lock,
    and on the root row only, so opening the form doesn't lock out other readers or wait
    on child rows: edits through the edit views and reviews lock the root row first.
    """
    model = type(obj)
    table = connection.ops.quote_name(model._meta.db_table)
    pk_column = connection.ops.quote_name(model._meta.pk.column)
    with transaction.atomic(), connection.cursor() as cursor:
        sql = f"SELECT 1 FROM {table} WHERE {pk_column} = %s FOR SHARE"  # noqa: S608
        cursor.execute(sql, [obj.pk])
        date = last_edited(model, obj.pk)
    return signing.dumps(
        [obj._meta.label_lower, str(obj.pk), date.isoformat() if date else None],
        salt=_BASE_SALT,
    )


def loaded_base(data, obj):
    """When ``obj`` had last been edited when its edit form, submitted with ``data``, was
    opened: ``(True, date or None)``, or ``(False, None)`` if the form didn't say or its
    value isn't valid for ``obj``.
    """
    try:
        label, pk, date = signing.loads(data.get(BASE_FIELD, ""), salt=_BASE_SALT)
    except signing.BadSignature, ValueError, TypeError:
        return False, None
    if label != obj._meta.label_lower or pk != str(obj.pk):
        return False, None
    return True, datetime.fromisoformat(date) if date else None


def edited_since_loaded(data, obj, user=None):
    """Whether ``obj`` (or a child) has been edited since its edit form, submitted with
    ``data``, was opened. ``False`` if the form doesn't say when (see ``loaded_base``).

    With ``user``, their own edits don't count: saving the same form twice (a
    double-clicked Save, or Back and Save again) only replaces what they saved first.
    """
    known, base = loaded_base(data, obj)
    return known and _edited_since(type(obj), obj.pk, base, exclude_user=user)


def lock_object(model, pk):
    """Lock the rows of the ``model`` object ``pk`` and of its children (credits,
    variants, attributions; ``child_lookups``), until the transaction ends.

    The root object's row first, then each child model's rows by pk: the order an edit
    saves them in, and the order ``review`` locks them in. A child added meanwhile isn't
    locked, but replaying a held change doesn't touch it.
    """
    list(model._base_manager.select_for_update().filter(pk=pk).values("pk"))
    for child_model, lookup in child_lookups(model, pk):
        rows = child_model._base_manager.select_for_update().filter(**lookup)
        list(rows.order_by("pk").values_list("pk", flat=True))


def submit(view, form, formsets):
    """Hold a validated create or edit for review, instead of saving it.

    An edit's base (``base_history_date``) is when the object had last been edited when
    the contributor opened the form (``BASE_FIELD``), so an edit saved while they filled
    it in isn't undone when the change is approved: the submission is refused instead.
    So is one whose form doesn't say when it was opened: without that, such an edit
    couldn't be told.

    Args:
        view: The create or update view (a ``FormsetEditMixin``); its ``object`` is the
            object edited, and its request's user the contributor.
        form: The view's validated form.
        formsets: Its validated formsets, ``{name: formset}``.

    Returns:
        The new held ``ChangeSet``.

    Raises:
        PendingChangeError: The object already has a held change waiting.
        EditedSinceLoadedError: The object has been edited since the form was opened.
        FormOutOfDateError: The form doesn't say when it was opened, or not validly.
        DuplicateChangeError: The contributor has the same create waiting already, e.g.
            from a double-clicked Save.
    """
    model = view.model
    instance = None if view.creates_object else view.object
    base = None
    if instance is not None:
        known, base = loaded_base(view.request.POST, instance)
        if not known:
            raise FormOutOfDateError
        if _edited_since(model, instance.pk, base):
            raise EditedSinceLoadedError
    uploads = {}
    for each in _all_forms(form, formsets):
        uploads.update(_uploads(each))
    contributor = view.request.user
    key = handlers.handler_key(model, "create" if view.creates_object else "update")
    payload = _payload(view.request.POST, uploads)
    stored = {}
    try:
        with transaction.atomic():
            if instance is None:
                _refuse_duplicate_create(contributor, key, payload, uploads)
            changeset = ChangeSet.objects.create(
                contributor=contributor,
                content_type=ContentType.objects.get_for_model(model),
                object_id=instance.pk if instance is not None else None,
                mode=ChangeSet.Mode.HELD,
                high_impact=is_high_impact(model),
                handler_key=key,
                payload=payload,
                base_history_date=base,
            )
            _store_files(changeset, uploads, stored)
            changeset.files = stored
            changeset.save(update_fields=["files", "modified"])
    except BaseException as exc:
        _delete_paths(stored.values())
        if isinstance(exc, IntegrityError) and _violated_constraint(exc) == (
            _ONE_PENDING_CONSTRAINT
        ):
            # Another submission got there first.
            raise PendingChangeError from exc
        raise
    return changeset


def _refuse_duplicate_create(contributor, key, payload, uploads):
    """Raise ``DuplicateChangeError`` if ``contributor`` has a held create of ``key``
    waiting with the same ``payload`` and the same ``uploads`` (by name and size: the
    payload leaves them out), e.g. from a double-clicked Save.

    ``one_pending_held_change_per_object`` can't catch it: a create has no object yet.
    The contributor's row is locked first, so two of their submissions are checked one
    after the other.
    """
    list(contributor._meta.model._base_manager.select_for_update().filter(pk=contributor.pk))
    candidates = ChangeSet.objects.filter(
        contributor=contributor,
        mode=ChangeSet.Mode.HELD,
        status=ChangeSet.Status.PENDING,
        object_id__isnull=True,
        handler_key=key,
        payload=payload,
    )
    submitted = {
        name: (PurePosixPath(upload.name).name, upload.size) for name, upload in uploads.items()
    }
    for candidate in candidates:
        if _stored_uploads(candidate) == submitted:
            raise DuplicateChangeError(candidate)


def _stored_uploads(changeset):
    """``{data name: (file name, size)}`` of the change's stored uploads."""
    storage = pending_storage()
    stored = {}
    for name, path in changeset.files.items():
        try:
            size = storage.size(path)
        except FileNotFoundError:
            size = None
        stored[name] = (PurePosixPath(path).name, size)
    return stored


def _violated_constraint(exc):
    """The name of the constraint an ``IntegrityError`` reports, or ``None``."""
    diag = getattr(exc.__cause__, "diag", None)
    return getattr(diag, "constraint_name", None)


# Rebuilding the forms.


def payload_data(changeset):
    """The stored POST data, as a ``QueryDict``."""
    data = QueryDict(mutable=True)
    for name, values in changeset.payload.items():
        data.setlist(name, values)
    return data


@cache
def _placeholder_image():
    """A 1x1 PNG, standing in for a stored upload that isn't read (see ``load_files``)."""
    image = BytesIO()
    Image.new("RGB", (1, 1)).save(image, format="PNG")
    return image.getvalue()


def load_files(changeset, contents=True):
    """The stored uploads, as the ``MultiValueDict`` a form takes for ``files``.

    Without ``contents``, each is a placeholder image with the stored file's name, so
    showing a change doesn't download every file it uploaded. Every upload is an image,
    and was validated when the change was submitted.

    Raises:
        HeldChangeError: A stored file is missing.
    """
    storage = pending_storage()
    missing = HeldChangeError(_("A file uploaded with this change is missing."))
    files = MultiValueDict()
    for name, path in changeset.files.items():
        if not contents:
            # A decided change's files have been deleted: only their names are shown.
            if changeset.status == ChangeSet.Status.PENDING and not storage.exists(path):
                raise missing
            content = _placeholder_image()
        else:
            try:
                with storage.open(path, "rb") as stored:
                    content = stored.read()
            except FileNotFoundError as exc:
                raise missing from exc
        filename = PurePosixPath(path).name
        content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        files[name] = SimpleUploadedFile(filename, content, content_type)
    return files


def bind(changeset, contents=True):
    """Rebuild the change's view, form and formsets (see ``handlers.bind_forms``), with
    its uploads' contents, or placeholders for them (see ``load_files``).

    Raises:
        HeldChangeError: The object it edits has been deleted, or an uploaded file is
            missing.
    """
    instance = None
    if changeset.object_id is not None:
        model = changeset.content_type.model_class()
        instance = model._default_manager.filter(pk=changeset.object_id).first()
        if instance is None:
            raise HeldChangeError(str(DELETED_MESSAGE))
    return handlers.bind_forms(
        changeset.handler_key,
        payload_data(changeset),
        load_files(changeset, contents),
        instance,
    )


def validate(view, form, formsets):
    """Validate the rebuilt forms; return their errors as messages (empty if valid)."""
    # Every formset is validated, even when the form isn't, so all errors are listed.
    valid = form.is_valid()
    valid = view.formsets_valid(form, formsets) and valid
    if valid:
        return []
    errors = _form_errors(form)
    for formset in formsets.values():
        title = capfirst(formset.model._meta.verbose_name_plural)
        errors += [f"{title}: {error}" for error in formset.non_form_errors()]
        for index, row in enumerate(formset.forms, start=1):
            errors += [f"{title} #{index}: {error}" for error in _form_errors(row)]
    return errors


def _form_errors(form):
    messages = []
    for name, errors in form.errors.items():
        for error in errors:
            if name == NON_FIELD_ERRORS or name not in form.fields:
                messages.append(error)
            else:
                messages.append(f"{form.fields[name].label or capfirst(name)}: {error}")
    return messages


def child_lookups(model, pk):
    """``[(child model, filter kwargs)]`` selecting the children reviewed with the
    ``model`` object ``pk`` (its credits, variants and attributions), in
    ``live.CHILD_MODELS`` order. The kwargs work on the children's history models too.
    """
    lookups = []
    for child_model, fk_name, _label_field in live.related_histories(model):
        fk = child_model._meta.get_field(fk_name)
        if hasattr(fk, "ct_field"):  # A GenericForeignKey.
            lookup = {
                fk.ct_field: ContentType.objects.get_for_model(model),
                fk.fk_field: pk,
            }
        else:
            lookup = {fk.attname: pk}
        lookups.append((child_model, lookup))
    return lookups


def _histories(model, pk):
    """Querysets of the history records of the ``model`` object ``pk``, and of the
    children reviewed with it (``child_lookups``).
    """
    histories = [_history(model).filter(**{model._meta.pk.attname: pk})]
    histories += [
        _history(child_model).filter(**lookup) for child_model, lookup in child_lookups(model, pk)
    ]
    return histories


def _history(model):
    return getattr(model, model._meta.simple_history_manager_attribute)


def last_edited(model, pk):
    """The date of the newest history record of the ``model`` object ``pk`` or of its
    children, or ``None`` if there is none.
    """
    dates = [
        history.order_by("-history_date").values_list("history_date", flat=True).first()
        for history in _histories(model, pk)
    ]
    return max((date for date in dates if date is not None), default=None)


def stale_problem(changeset):
    """Why the change can't be approved because what it edits has been edited or deleted
    since it was submitted (``STALE_MESSAGE`` or ``DELETED_MESSAGE``), or ``None``.

    Edits are told from the object's history, and its children's, not from its
    ``modified``: comicsdb's signals also bump ``modified`` when only related objects
    change (an issue saved in a series, an issue linked to a character), and do it with
    ``update()``, which writes no history.
    """
    if changeset.object_id is None:
        return None
    model = changeset.content_type.model_class()
    if model is None or not model._base_manager.filter(pk=changeset.object_id).exists():
        return str(DELETED_MESSAGE)
    if _edited_since(model, changeset.object_id, changeset.base_history_date):
        return str(STALE_MESSAGE)
    return None


def _edited_since(model, pk, base, exclude_user=None):
    """Whether the ``model`` object ``pk`` or its children have history newer than
    ``base`` (any history, if ``base`` is ``None``), not counting ``exclude_user``'s.
    """
    histories = _histories(model, pk)
    if base is not None:
        histories = [history.filter(history_date__gt=base) for history in histories]
    if exclude_user is not None:
        # Keeps the records with no user, which may be anyone's.
        histories = [history.exclude(history_user=exclude_user) for history in histories]
    return any(history.exists() for history in histories)


def is_stale(changeset):
    """Whether what the change edits has been edited or deleted since it was submitted,
    so it can't be approved.
    """
    return stale_problem(changeset) is not None


# Applying.

_collected = ContextVar("moderation_held_records", default=None)


def collect_record(sender, history_instance, **kwargs):
    """``post_create_historical_record`` receiver: note the records ``apply`` writes."""
    records = _collected.get()
    if records is not None:
        records.append(history_instance)


def _attribute(records, changeset):
    """Record the replay's writes as the contributor's, with the approval as the reason.

    Done afterwards, in one update per history model, because the forms save child
    objects (credits, variants, ...) and links that ``_history_user`` can't be set on.
    """
    ids_by_model = {}
    for record in records:
        ids_by_model.setdefault(type(record), []).append(record.history_id)
    for history_model, ids in ids_by_model.items():
        history_model.objects.filter(history_id__in=ids).update(
            history_user=changeset.contributor, history_change_reason=change_reason(changeset)
        )


def apply(changeset, saved_files=None):
    """Save a held change: replay its forms as its contributor.

    Runs in the caller's transaction, after the caller has checked the change isn't
    stale. Sets the changeset's ``object_id`` (for a create), ``history_refs`` and
    ``base_date`` from what the replay saved.

    The uploads it stores in media storage are added to ``saved_files``, as
    ``(storage, name)``, so the caller can delete them if its transaction rolls back
    (``delete_saved_files``): storing a file isn't undone by a rollback. If the replay
    fails, it deletes those it stored itself.

    Returns:
        The saved object.

    Raises:
        HeldChangeError: The object is gone, the data no longer validates, or saving it
            clashes with data saved since (e.g. a duplicate issue number).
    """
    view, form, formsets = bind(changeset)
    if errors := validate(view, form, formsets):
        raise HeldChangeError(
            _("The submitted data is no longer valid: %(errors)s") % {"errors": "; ".join(errors)}
        )
    token = _collected.set([])
    try:
        # A savepoint, so a failed save leaves the review's transaction usable.
        with suppress_changesets(), transaction.atomic():
            obj = view.save_forms(form, formsets, changeset.contributor)
        records = _collected.get()
    except BaseException as exc:
        delete_saved_files(_saved_uploads(changeset, form, formsets))
        if isinstance(exc, IntegrityError):
            raise HeldChangeError(
                _("It can't be applied, because it clashes with data saved since.")
            ) from exc
        raise
    finally:
        _collected.reset(token)
    if saved_files is not None:
        saved_files.extend(_saved_uploads(changeset, form, formsets))
    _attribute(records, changeset)
    changeset.object_id = obj.pk
    changeset.history_refs = [live.history_ref(record) for record in records]
    changeset.base_date = min((r.history_date for r in records), default=None)
    changeset.save(update_fields=["object_id", "history_refs", "base_date", "modified"])
    return obj


def _saved_uploads(changeset, form, formsets):
    """``(storage, name)`` of each of the change's uploads the replay has stored."""
    saved = []
    for each in _all_forms(form, formsets):
        for name in each.fields:
            if each.add_prefix(name) not in changeset.files:
                continue
            file = getattr(each.instance, name, None)
            # Not committed: the replay failed before saving the object it belongs to.
            if isinstance(file, FieldFile) and file.name and file._committed:
                saved.append((file.storage, file.name))
    return saved


def delete_saved_files(saved_files):
    """Delete uploads a replay stored (``apply``'s ``saved_files``), once what saved them
    has been rolled back. Each was stored under a name of its own (``avoid_overwrite``).

    Not checked with ``exists()`` first: deleting a file that isn't there is no error
    (in local and S3 storage alike), and the check would cost S3 a request per file.
    """
    for storage, name in saved_files:
        storage.delete(name)


# Cleaning up.


def _delete_paths(paths):
    """Delete ``paths`` from the pending storage; one already gone is no error."""
    storage = pending_storage()
    for path in paths:
        storage.delete(path)


def delete_files(changeset):
    """Delete the change's stored uploads once the transaction commits.

    Approved ones have been saved to the object by then, as copies.
    """
    if changeset.files:
        # robust: the decision is already saved, so a storage error is logged, not raised.
        transaction.on_commit(partial(_delete_paths, list(changeset.files.values())), robust=True)


def changeset_post_delete(sender, instance, **kwargs):
    """``post_delete`` receiver for ``ChangeSet``: delete its stored uploads when it is
    deleted rather than decided (in the admin, or with its contributor's account).
    """
    delete_files(instance)


# Showing a held change.


@dataclass
class FieldChange:
    label: str
    old: str
    new: str
    #: Where to see the image the field has now, or the one the change uploads; empty
    #: for a field that isn't a file, or a file that can't be shown.
    old_url: str = ""
    new_url: str = ""
    #: The Comic Vine or GCD page an external id names; empty for another field.
    old_link: str = ""
    new_link: str = ""


@dataclass
class RowChange:
    """A formset row the change adds, changes or deletes."""

    #: "+", "~" or "-", as on the history pages.
    kind: str
    label: str
    changes: list = field(default_factory=list)


@dataclass
class FormsetChanges:
    title: str
    rows: list = field(default_factory=list)


@dataclass
class HeldDiff:
    """What a held change would do, for the reviewer."""

    fields: list = field(default_factory=list)
    formsets: list = field(default_factory=list)
    #: Why it can't be applied as it stands; empty if it can.
    problems: list = field(default_factory=list)

    @property
    def empty(self):
        return not self.fields and not any(f.rows for f in self.formsets)


def _display_objects(form_field, value):
    """A ``ModelChoiceField``'s or ``ModelMultipleChoiceField``'s ``value`` (objects or
    their pks) as text.
    """
    items = list(value) if isinstance(form_field, forms.ModelMultipleChoiceField) else [value]
    objects = [item for item in items if isinstance(item, Model)]
    if pks := [item for item in items if not isinstance(item, Model)]:
        found = list(form_field.queryset.filter(pk__in=pks))
        # A pk no longer found (e.g. a deleted creator) is shown as it is.
        found_pks = {str(obj.pk) for obj in found}
        objects += found + [pk for pk in pks if str(pk) not in found_pks]
    return ", ".join(sorted(str(obj) for obj in objects))


def _display(form_field, value):
    """``value`` of ``form_field`` as text for a diff."""
    if value is None or (isinstance(value, str | list | tuple) and not value):
        return ""
    if value is False and not isinstance(form_field, forms.BooleanField):
        return ""  # A file field's "clear".
    if isinstance(form_field, forms.ModelChoiceField):
        return _display_objects(form_field, value)
    if isinstance(value, FieldFile | UploadedFile):
        return PurePosixPath(value.name).name
    label = str
    if isinstance(form_field, forms.ChoiceField):
        choices = dict(form_field.choices)

        def label(item):
            return str(choices.get(item, choices.get(str(item), item)))

    # A multiple choice, or an array field's items (alternative names, aliases, ...).
    if isinstance(value, list | tuple):
        return ", ".join(label(item) for item in value)
    return label(value)


def _old(form, name):
    return _display(form.fields[name], form.get_initial_for_field(form.fields[name], name))


def _new(form, name):
    cleaned = getattr(form, "cleaned_data", {})
    value = cleaned[name] if name in cleaned else form[name].data
    return _display(form.fields[name], value)


def _label(form, name):
    return str(form.fields[name].label or capfirst(name.replace("_", " ")))


#: Formset fields that tie a row to its object or to the formset, not data.
_ROW_BOOKKEEPING = frozenset({"id", "DELETE", "ORDER"})


def upload_url(changeset, data_name):
    """Where the stored upload of ``data_name`` is shown (``views.PendingFileView``), or
    "" if there is none: a decided change's uploads have been deleted.
    """
    if changeset.status != ChangeSet.Status.PENDING or data_name not in changeset.files:
        return ""
    return reverse("moderation:file", args=[changeset.pk, data_name])


def _file_urls(form, name, uploads):
    """``(old_url, new_url)`` of file field ``name``: the URL of the file it has now, and
    the one ``uploads`` (``data name -> URL``) gives for what the change uploads.
    """
    if not isinstance(form.fields[name], forms.FileField):
        return "", ""
    initial = form.get_initial_for_field(form.fields[name], name)
    old_url = initial.url if isinstance(initial, FieldFile) and initial else ""
    return old_url, uploads(form.add_prefix(name)) if uploads else ""


def _form_changes(form, creating, skipped=frozenset(), uploads=None):
    """The fields ``form`` sets (``creating``) or changes, as ``FieldChange``s.

    ``uploads`` maps the data name of a stored upload to the URL that shows it.
    """
    model_fields = {f.name for f in form._meta.model._meta.get_fields()}
    changes = []
    for name in form.fields:
        if name in skipped:
            continue
        if name not in model_fields:
            continue  # A form-only flag, e.g. the issue form's desc_solicitation_kept.
        new = _new(form, name)
        # A create's unset fields, unchecked boxes included, aren't data it sets.
        if creating and (not new or getattr(form, "cleaned_data", {}).get(name) is False):
            continue
        old = "" if creating else _old(form, name)
        # Compared for every field, not only changed_data, which compares the submitted
        # data with the initial: a form's clean() can change a value too (the issue form
        # unsets desc_is_solicitation when the description changes), and approving saves
        # what it cleaned.
        if old != new:
            old_url, new_url = _file_urls(form, name, uploads)
            model = form._meta.model
            changes.append(
                FieldChange(
                    _label(form, name),
                    old,
                    new,
                    old_url="" if creating else old_url,
                    new_url=new_url if new else "",
                    old_link=external_url(model, name, old),
                    new_link=external_url(model, name, new),
                )
            )
    return changes


def _row_label(formset, row):
    label_field = live.CHILD_MODELS.get(formset.model._meta.label_lower, (None, None))[1]
    if label_field in row.fields:
        new = _new(row, label_field)
        if new:
            return new
        if row.instance.pk is not None:
            return _old(row, label_field)
    return str(row.instance) if row.instance.pk is not None else ""


def _formset_changes(formset, uploads=None):
    result = FormsetChanges(capfirst(formset.model._meta.verbose_name_plural))
    # An inline formset's foreign key to the object isn't data.
    fk = getattr(formset, "fk", None)
    skipped = _ROW_BOOKKEEPING | ({fk.name} if fk is not None else set())
    for row in formset.forms:
        existing = row.instance.pk is not None
        deleted = formset.can_delete and getattr(row, "cleaned_data", {}).get("DELETE")
        if deleted and not existing:
            continue  # Added, then removed again: the formset doesn't save it.
        if deleted:
            result.rows.append(RowChange("-", _row_label(formset, row)))
        elif not existing and row.has_changed():
            result.rows.append(
                RowChange("+", _row_label(formset, row), _form_changes(row, True, skipped, uploads))
            )
        elif (
            existing
            and row.has_changed()
            and (changes := _form_changes(row, False, skipped, uploads))
        ):
            result.rows.append(RowChange("~", _row_label(formset, row), changes))
    return result


def describe(changeset):
    """Return a ``HeldDiff`` of what ``changeset`` would change if approved now.

    Its uploads aren't downloaded (see ``load_files``): only ``apply`` reads them. A
    rejected or withdrawn change is described too, against the object's current values,
    so its contributor can see what they proposed; it has no problems.
    """
    pending = changeset.status == ChangeSet.Status.PENDING
    try:
        view, form, formsets = bind(changeset, contents=False)
    except HeldChangeError as exc:
        return HeldDiff(problems=[str(exc)] if pending else [])
    problems = []
    if pending and (problem := stale_problem(changeset)) is not None:
        problems.append(problem)
    # Validated either way: the diff shows the cleaned values.
    errors = validate(view, form, formsets)
    if pending:
        problems += errors
    creating = changeset.object_id is None
    uploads = partial(upload_url, changeset)
    return HeldDiff(
        fields=_form_changes(form, creating, uploads=uploads),
        formsets=[_formset_changes(formset, uploads) for formset in formsets.values()],
        problems=problems,
    )

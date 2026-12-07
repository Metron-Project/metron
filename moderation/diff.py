"""The net effect of a live changeset, object by object.

A live changeset lists the history records of a contributor's edits to one root object
and its children. For each object they touch this finds the record before the changeset
(its *base*, the state a revert restores) and the changeset's last record, and diffs the
two, so a value changed and changed back doesn't show, and a reviewer sees one entry per
object however many saves the edits took.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from functools import cached_property

from django.apps import apps
from django.db.models import ManyToManyField
from django.forms.models import model_to_dict
from simple_history import utils as history_utils
from simple_history.models import ModelChange, ModelDelta

from comicsdb import history_diff
from moderation import live

#: Bookkeeping fields every edit changes; left out of diffs and scoring.
EXCLUDED_FIELDS = frozenset({"modified", "created_on", "created_by", "edited_by", "cover_hash"})


#: Stands for every field, when a whole object was created or deleted.
ALL_FIELDS = "*"


@dataclass
class ObjectChanges:
    """A changeset's records for one object, oldest first, and what they add up to."""

    model: type
    pk: int
    records: list
    #: The object's record before the changeset, or ``None`` if it has none.
    base: object = None
    #: Records of the object since the changeset began that aren't in it, oldest first,
    #: each with ``changed_fields``: what it changed (see ``_record_changes``).
    later_records: list = field(default_factory=list)
    #: Not the root object or one of its children, but changed by the same edits: the
    #: other side of a link, or a deletion a delete of the root cascaded to.
    secondary: bool = False

    @property
    def first(self):
        return self.records[0]

    @property
    def last(self):
        return self.records[-1]

    @property
    def created(self):
        """The changeset created the object."""
        return self.first.history_type == "+" and (
            self.base is None or self.base.history_type == "-"
        )

    @property
    def deleted(self):
        """The changeset deleted the object."""
        return self.last.history_type == "-"

    @property
    def display_type(self):
        """ "+", "~" or "-", as on the history pages."""
        if self.deleted:
            return "-"
        return "+" if self.created else "~"

    @property
    def net_unchanged(self):
        """Created and deleted again inside the changeset: nothing to review or revert."""
        return self.created and self.deleted

    @cached_property
    def changes(self):
        """The net ``ModelChange`` list (see ``net_changes``)."""
        return net_changes(self)

    @cached_property
    def conflicts(self):
        """The fields (or ``ALL_FIELDS``) that other edits changed after the changeset
        began and that it changed too, so a revert would undo their work.
        """
        if not self.later_records or self.net_unchanged:
            return set()
        if self.created or self.deleted:
            return {ALL_FIELDS}
        theirs = {}
        for record in self.later_records:
            for name, ids in record.changed_fields.items():
                if name == ALL_FIELDS:
                    return {ALL_FIELDS}
                theirs.setdefault(name, set()).update(ids or ())
        conflicts = set()
        for name, ids in _changed_fields(self.model, self.changes).items():
            if name not in theirs:
                continue
            # An M2M field conflicts only if both changed links to the same objects.
            if ids is None or theirs[name] & ids:
                conflicts.add(name)
        return conflicts

    @property
    def conflicted(self):
        return bool(self.conflicts)


def _m2m_change_ids(model, change):
    """The ids an M2M ``change`` links or unlinks, or ``None`` for another field."""
    m2m_field = history_diff.get_field(model, change.field, ManyToManyField)
    if m2m_field is None:
        return None
    old = set(history_diff.extract_m2m_ids(m2m_field, change.old) or ())
    new = set(history_diff.extract_m2m_ids(m2m_field, change.new) or ())
    return old ^ new


def _changed_fields(model, changes):
    """Map each changed field to the ids it linked or unlinked (``None`` for a field
    that isn't M2M).
    """
    return {change.field: _m2m_change_ids(model, change) for change in changes}


def _record_changes(model, previous, record):
    """What ``record`` changed since ``previous``, as ``_changed_fields`` returns."""
    if previous is None or "-" in (previous.history_type, record.history_type):
        return {ALL_FIELDS: None}
    if record.history_type == "+":
        return {ALL_FIELDS: None}
    return _changed_fields(
        model, record.diff_against(previous, excluded_fields=EXCLUDED_FIELDS).changes
    )


def load_records(changeset):
    """Return the changeset's history records, oldest first. Missing ones are skipped."""
    ids_by_label = defaultdict(list)
    for label, history_id in changeset.history_refs:
        ids_by_label[label].append(history_id)
    records = []
    for label, ids in ids_by_label.items():
        try:
            history_model = apps.get_model(label)
        except LookupError:
            continue
        records.extend(history_model.objects.select_related("history_user").filter(pk__in=ids))
    records.sort(key=lambda record: (record.history_date, record.history_id))
    return records


def _history_manager(model):
    return model._meta.simple_history_manager_attribute


def _later_records(model, pk, base, first_id, refs):
    """The object's records since ``first_id`` that aren't in ``refs``, each with
    ``changed_fields`` set.
    """
    history = getattr(model, _history_manager(model))
    records = history.filter(**{model._meta.pk.attname: pk}, history_id__gte=first_id)
    later = []
    previous = base
    for record in records.order_by("history_id"):
        if tuple(live.history_ref(record)) not in refs:
            record.changed_fields = _record_changes(model, previous, record)
            later.append(record)
        previous = record
    return later


def object_changes(changeset):
    """Return an ``ObjectChanges`` for each object the changeset touches.

    The root object comes first, then its children, then secondary objects, each in the
    order they were first changed.
    """
    grouped = {}
    for record in load_records(changeset):
        key = history_diff.record_key(record)
        grouped.setdefault(key, []).append(record)

    root_model = changeset.content_type.model_class()
    root_key = (root_model, changeset.object_id)
    refs = {tuple(ref) for ref in changeset.history_refs}
    objects = []
    for (model, pk), records in grouped.items():
        history = getattr(model, _history_manager(model))
        first_id = records[0].history_id
        base = (
            history.filter(**{model._meta.pk.attname: pk}, history_id__lt=first_id)
            .order_by("-history_id")
            .first()
        )
        objects.append(
            ObjectChanges(
                model,
                pk,
                records,
                base=base,
                later_records=_later_records(model, pk, base, first_id, refs),
                secondary=(model, pk) != root_key and live.root_of(records[0]) != root_key,
            )
        )

    def order(changes):
        if (changes.model, changes.pk) == root_key:
            return 0
        return 2 if changes.secondary else 1

    objects.sort(key=order)
    return objects


def find_root(changeset, objects):
    """Return the root object's ``ObjectChanges`` from ``objects``, or ``None``."""
    root_model = changeset.content_type.model_class()
    for changes in objects:
        if changes.model is root_model and changes.pk == changeset.object_id:
            return changes
    return None


def _included_fields(record):
    """The fields a creation lists: tracked and editable, but not the id or bookkeeping."""
    return {
        f.name
        for f in record.tracked_fields
        if f.editable and not f.primary_key and f.name not in EXCLUDED_FIELDS
    }


def _m2m_rows(record, field_name):
    """A record's M2M snapshot in ``diff_against``'s format: a list of row dicts."""
    original_field = record.instance_type._meta.get_field(field_name)
    reverse_name = history_utils.get_m2m_reverse_field_name(original_field)
    queryset = getattr(record, field_name).order_by(reverse_name)
    names = [
        f.name
        for f in queryset.model._meta.fields
        if f.editable and f.name not in ("id", "m2m_history_id", "history")
    ]
    return list(queryset.values(*names))


def m2m_ids(record, field_name):
    """The ids of the objects ``record``'s snapshot of M2M ``field_name`` links to."""
    original_field = record.instance_type._meta.get_field(field_name)
    reverse_name = history_utils.get_m2m_reverse_field_name(original_field)
    return set(getattr(record, field_name).values_list(reverse_name, flat=True))


def _is_default(record, name, value):
    field = record.instance_type._meta.get_field(name)
    return field.has_default() and value == field.get_default()


def _creation_changes(record):
    """Changes listing every value ``record`` sets, for an object created from nothing.

    Values left empty or at the field's default aren't listed.
    """
    m2m_names = {f.name for f in record._history_m2m_fields}
    names = _included_fields(record) - m2m_names
    values = model_to_dict(record, fields=names)
    changes = [
        ModelChange(name, None, value)
        for name, value in values.items()
        if value not in (None, "", [], {})
        and not _is_default(record, name, value)
        # A money field's currency has a default; show it only with an amount.
        and not (name.endswith("_currency") and values.get(name.removesuffix("_currency")) is None)
    ]
    for name in m2m_names - set(EXCLUDED_FIELDS):
        if rows := _m2m_rows(record, name):
            changes.append(ModelChange(name, [], rows))
    changes.sort(key=lambda change: change.field)
    return changes


def net_changes(changes):
    """The ``ModelChange`` list for ``changes``: base to last record.

    Empty for a deleted object (the deletion is the change) and for one created and
    deleted inside the changeset.
    """
    if changes.deleted:
        return []
    if changes.created:
        return _creation_changes(changes.last)
    if changes.base is None:
        # Tracked only since this changeset: diff its own records instead.
        if len(changes.records) < 2:  # noqa: PLR2004
            return []
        base = changes.first
    else:
        base = changes.base
    return list(changes.last.diff_against(base, excluded_fields=EXCLUDED_FIELDS).changes)


#: Secondary objects shown on a changeset page at most; deleting a character can unlink
#: it from thousands of issues.
MAX_SECONDARY_SHOWN = 50


def describe(changeset, objects=None):
    """Return the changeset's objects ready to show, and how many were left out.

    Each is its last history record, with ``delta``, ``history_target``,
    ``display_history_type`` and ``object_changes`` set and ids in the changes replaced
    by names (see ``comicsdb.history_diff``). Objects created and deleted again inside
    the changeset are left out, and secondary ones past ``MAX_SECONDARY_SHOWN``.

    Returns:
        ``(records, hidden)``.
    """
    if objects is None:
        objects = object_changes(changeset)
    shown = [changes for changes in objects if not changes.net_unchanged]
    secondary = [changes for changes in shown if changes.secondary]
    hidden = max(0, len(secondary) - MAX_SECONDARY_SHOWN)
    if hidden:
        shown = shown[: len(shown) - hidden]  # Secondary objects come last.
    records = []
    for changes in shown:
        record = changes.last
        record.delta = ModelDelta(
            changes.changes, [c.field for c in changes.changes], changes.base, record
        )
        record.display_history_type = changes.display_type
        record.object_changes = changes
        records.append(record)
    root_model = changeset.content_type.model_class()
    history_diff.label_records(records, root_model, live.related_histories(root_model))
    history_diff.resolve_deltas(records)
    return records, hidden

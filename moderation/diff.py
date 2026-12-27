"""The net effect of a live changeset, object by object.

A live changeset lists the history records of a contributor's edits to one root object
and its children. For each object they touch this finds the record before the changeset
(its *base*, the state a revert restores) and the changeset's last record, and diffs the
two, so a value changed and changed back doesn't show, and a reviewer sees one entry per
object however many saves the edits took.
"""

from collections import defaultdict
from dataclasses import dataclass, field, replace
from functools import cached_property

from django.apps import apps
from django.core.exceptions import FieldDoesNotExist
from django.db.models import FileField, ManyToManyField, Q
from django.forms.models import model_to_dict
from django.utils.text import capfirst
from simple_history import utils as history_utils
from simple_history.models import ModelChange, ModelDelta

from comicsdb import history_diff
from comicsdb.external_links import external_url
from moderation import live
from moderation.models import ChangeSet

#: Bookkeeping fields every edit changes; left out of diffs and scoring.
EXCLUDED_FIELDS = frozenset({"modified", "created_on", "created_by", "edited_by", "cover_hash"})


#: Stands for every field, when a whole object was created or deleted.
ALL_FIELDS = "*"


@dataclass
class ObjectChanges:
    """A changeset's records for one object, oldest first, and what they add up to."""

    model: type
    pk: int
    #: The changeset's records of the object, oldest first.
    records: list
    #: The object's record before the changeset, or ``None`` if it has none.
    base: object = None
    #: All the object's records since the changeset's first, oldest first: its own and
    #: other edits', which may come between them.
    history: list = field(default_factory=list)
    #: The changeset's refs, as ``(label, id)`` tuples.
    refs: frozenset = frozenset()
    #: Not the root object or one of its children, but changed by the same edits: the
    #: other side of a link, or a deletion a delete of the root cascaded to.
    secondary: bool = False
    #: For a secondary object, the objects whose edit or deletion can have changed its
    #: links, as ``(model, pk)``: the root, and any the changeset deleted.
    causes: frozenset = frozenset()
    #: ``delta``'s results, by the history ids of the two records.
    _deltas: dict = field(default_factory=dict, init=False, repr=False, compare=False)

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

    def is_own(self, record):
        return tuple(live.history_ref(record)) in self.refs

    def delta(self, previous, record):
        """``record.diff_against(previous)``, without the bookkeeping fields.

        Each pair is diffed once: ``own_fields``, ``conflicts`` and ``net_changes`` can
        ask for the same one (e.g. base to last, when the changeset has one record), and
        each diff reads every M2M field's snapshot of both records.
        """
        key = (previous.history_id, record.history_id)
        if key not in self._deltas:
            self._deltas[key] = record.diff_against(previous, excluded_fields=EXCLUDED_FIELDS)
        return self._deltas[key]

    def record_changes(self, previous, record):
        """What ``record`` changed since ``previous``, as ``_changed_fields`` returns."""
        if previous is None or "-" in (previous.history_type, record.history_type):
            return {ALL_FIELDS: None}
        if record.history_type == "+":
            return {ALL_FIELDS: None}
        return _changed_fields(self.model, self.delta(previous, record).changes)

    def with_previous(self):
        """``(previous record, record)`` for each record in ``history``."""
        previous = self.base
        for record in self.history:
            yield previous, record
            previous = record

    @cached_property
    def later_records(self):
        """Records since the changeset began that aren't in it, oldest first."""
        return [record for record in self.history if not self.is_own(record)]

    @cached_property
    def own_fields(self):
        """What the changeset's own records changed, each against the record just before
        it, as ``_changed_fields`` returns: a value another edit saved in between, and
        a later save of the contributor's carried over unchanged, isn't theirs.

        A secondary object was changed only by a link to one of ``causes``. Anything else
        its record differs in was changed earlier without a record of its own, e.g. the
        links of an object whose first record was written without them.
        """
        fields = {}
        for previous, record in self.with_previous():
            if not self.is_own(record):
                continue
            if previous is None and record.history_type == "~":
                continue  # Tracked only from here: nothing to compare it with.
            for name, ids in self.record_changes(previous, record).items():
                if self.secondary and name != ALL_FIELDS:
                    ids = self._caused_links(name, ids)  # noqa: PLW2901
                    if not ids:
                        continue
                if ids is None:
                    fields.setdefault(name, None)
                else:
                    fields[name] = (fields.get(name) or set()) | ids
        return fields

    def _caused_links(self, name, ids):
        """The ``ids`` that changed in M2M field ``name`` that are ``causes``; empty for a
        field that isn't M2M (``ids`` is ``None``).
        """
        if ids is None:
            return set()
        related = self.model._meta.get_field(name).related_model
        return {pk for pk in ids if (related, pk) in self.causes}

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
        for previous, record in self.with_previous():
            if self.is_own(record):
                continue
            for name, ids in self.record_changes(previous, record).items():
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


def _only_own(model, change, own_fields):
    """``change`` limited to what the changeset itself changed, or ``None`` if nothing
    is left: an M2M change keeps only the links it made or removed.
    """
    if change.field not in own_fields:
        return None
    ids = own_fields[change.field]
    if ids is None:
        return change
    m2m_field = history_diff.get_field(model, change.field, ManyToManyField)
    key = m2m_field.m2m_reverse_field_name()

    def own_rows(rows):
        return [row for row in rows or () if isinstance(row, dict) and row.get(key) in ids]

    old, new = own_rows(change.old), own_rows(change.new)
    if old == new:
        return None
    return replace(change, old=old, new=new)


def load_refs(changeset):
    """Group the changeset's refs: ``{history model: [history ids]}``. Refs to models
    that no longer exist are skipped.
    """
    ids_by_label = defaultdict(list)
    for label, history_id in changeset.history_refs:
        ids_by_label[label].append(history_id)
    grouped = {}
    for label, ids in ids_by_label.items():
        try:
            grouped[apps.get_model(label)] = ids
        except LookupError:
            continue
    return grouped


def _history_manager(model):
    return model._meta.simple_history_manager_attribute


#: How many objects one batched query looks up.
BATCH_SIZE = 500


def _batched_or(pk_attname, firsts, lookup):
    """``Q`` filters, one per batch of objects, for each object's records ``lookup``
    (``"lt"`` or ``"gte"``) its first record in the changeset.
    """
    items = list(firsts.items())
    for start in range(0, len(items), BATCH_SIZE):
        condition = Q()
        for pk, first_id in items[start : start + BATCH_SIZE]:
            condition |= Q(**{pk_attname: pk, f"history_id__{lookup}": first_id})
        yield condition


def object_changes(changeset):
    """Return an ``ObjectChanges`` for each object the changeset touches.

    The root object comes first, then its children, then secondary objects, each in the
    order they were first changed. Records are looked up in batches per history model,
    so a changeset touching thousands of objects costs a few queries, not thousands.
    """
    root_model = changeset.content_type.model_class()
    root_key = (root_model, changeset.object_id)
    refs = frozenset(tuple(ref) for ref in changeset.history_refs)
    objects = []
    for history_model, ids in load_refs(changeset).items():
        model = history_model.instance_type
        pk_attname = model._meta.pk.attname
        firsts = {}
        for pk, history_id in history_model.objects.filter(pk__in=ids).values_list(
            pk_attname, "history_id"
        ):
            firsts[pk] = min(history_id, firsts.get(pk, history_id))
        bases = {}
        histories = defaultdict(list)
        for condition in _batched_or(pk_attname, firsts, "lt"):
            queryset = history_model.objects.filter(condition).order_by(pk_attname, "-history_id")
            for base in queryset.distinct(pk_attname):
                bases[getattr(base, pk_attname)] = base
        for condition in _batched_or(pk_attname, firsts, "gte"):
            queryset = history_model.objects.filter(condition).select_related("history_user")
            for record in queryset.order_by("history_id"):
                histories[getattr(record, pk_attname)].append(record)
        for pk, history in histories.items():
            own = [record for record in history if tuple(live.history_ref(record)) in refs]
            objects.append(
                ObjectChanges(
                    model,
                    pk,
                    own,
                    base=bases.get(pk),
                    history=history,
                    refs=refs,
                    secondary=(model, pk) != root_key and live.root_of(own[0]) != root_key,
                )
            )

    causes = frozenset({root_key} | {(c.model, c.pk) for c in objects if c.deleted})
    for changes in objects:
        if changes.secondary:
            changes.causes = causes

    def order(changes):
        if (changes.model, changes.pk) == root_key:
            return 0, changes.first.history_date
        return (2 if changes.secondary else 1), changes.first.history_date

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
    """The ``ModelChange`` list for ``changes``: base to last record, limited to the
    fields and links the changeset's own records changed (``ObjectChanges.own_fields``).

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
    delta = changes.delta(base, changes.last)
    own = (_only_own(changes.model, change, changes.own_fields) for change in delta.changes)
    return [change for change in own if change is not None]


@dataclass(frozen=True)
class FileChange(ModelChange):
    """A file field's change, with the URLs that show its files (empty if none)."""

    old_url: str = ""
    new_url: str = ""


def _file_url(field, value):
    """The URL of the file ``value`` names, or "" if there is none: a file an edit that
    isn't reviewed replaced, or another changeset's decision, has been deleted.
    """
    name = getattr(value, "name", value)
    if not name or not field.storage.exists(name):
        return ""
    return field.storage.url(name)


def _with_file_urls(record):
    """``record``'s delta, its file fields' changes made ``FileChange``s."""
    changes = []
    for change in record.delta.changes:
        try:
            model_field = record.instance_type._meta.get_field(change.field)
        except FieldDoesNotExist:
            model_field = None
        if isinstance(model_field, FileField):
            changes.append(
                FileChange(
                    change.field,
                    change.old,
                    change.new,
                    old_url=_file_url(model_field, change.old),
                    new_url=_file_url(model_field, change.new),
                )
            )
        else:
            changes.append(change)
    return replace(record.delta, changes=changes)


@dataclass(frozen=True)
class LinkChange(ModelChange):
    """An external id's change, with the URLs of the pages its ids name (empty if none)."""

    old_link: str = ""
    new_link: str = ""


def _with_external_links(record):
    """``record``'s delta, its external ids' changes made ``LinkChange``s."""
    changes = []
    for change in record.delta.changes:
        old_link = external_url(record.instance_type, change.field, change.old)
        new_link = external_url(record.instance_type, change.field, change.new)
        if old_link or new_link:
            changes.append(
                LinkChange(
                    change.field, change.old, change.new, old_link=old_link, new_link=new_link
                )
            )
        else:
            changes.append(change)
    return replace(record.delta, changes=changes)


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
    # label_records gives the root model's records just its name ("Issue"); name a
    # secondary one (e.g. a reprinted issue) so it can't be taken for the root.
    same_model = [
        record
        for record in records
        if record.object_changes.secondary and record.instance_type is root_model
    ]
    verbose_name = capfirst(root_model._meta.verbose_name)
    for record, name in zip(same_model, history_diff.record_names(same_model), strict=True):
        pk = getattr(record, root_model._meta.pk.attname)
        record.history_target = f"{verbose_name}: {name or f'#{pk}'}"
    history_diff.resolve_deltas(records)
    for record in records:
        if record.delta.changes:
            record.delta = _with_external_links(record)
    # While it waits, the files it replaced and uploaded are both kept (``files``); once
    # decided, one of them is deleted.
    if changeset.status == ChangeSet.Status.PENDING:
        for record in records:
            if record.delta.changes:
                record.delta = _with_file_urls(record)
    return records, hidden

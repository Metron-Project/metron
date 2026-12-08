"""Build readable diffs from django-simple-history records.

Shared by the history pages (``comicsdb.views.history.HistoryListView``) and the review
queue, which both show an object's changes merged with its children's (credits, variants,
attributions), with ids and choice codes replaced by names.

``related_histories`` is a sequence of ``(child_model, fk_name)`` or
``(child_model, fk_name, label_field)`` entries. ``fk_name`` may name a ForeignKey or a
GenericForeignKey. ``label_field`` names the field shown in a child's label (a ForeignKey
shows the related object's name, a field with choices its display value); without it the
label is ``str(child)``. Child models must be tracked by django-simple-history.
"""

import logging
from collections import defaultdict
from dataclasses import replace
from datetime import timedelta

from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ObjectDoesNotExist
from django.db import models
from django.utils.text import capfirst
from django.utils.translation import gettext as _

LOGGER = logging.getLogger(__name__)

#: An object's records by the same user this close together are shown as one change,
#: e.g. a credit's save followed by its role updates.
DEFAULT_MERGE_WINDOW = timedelta(seconds=5)


def child_filter(model, obj, child_model, fk_name):
    """Filter kwargs selecting ``child_model`` history that belongs to ``obj``.

    ``fk_name`` is a ForeignKey to ``obj``, or a GenericForeignKey (e.g. Attribution's
    ``content_object``), which is matched on content type and object id.
    """
    field = child_model._meta.get_field(fk_name)
    if isinstance(field, GenericForeignKey):
        content_type = ContentType.objects.get_for_model(model)
        return {f"{field.ct_field}_id": content_type.pk, field.fk_field: obj.pk}
    return {f"{fk_name}_id": obj.pk}


def collect_records(obj, related_histories=()):
    """Return ``obj``'s history and its children's (deleted children included), newest
    first.
    """
    model = type(obj)
    # select_related avoids N+1 queries on history_user.
    records = list(obj.history.select_related("history_user"))
    for child_model, fk_name, *_label_field in related_histories:
        records.extend(
            child_model.history.select_related("history_user").filter(
                **child_filter(model, obj, child_model, fk_name)
            )
        )
    records.sort(key=lambda record: record.history_date, reverse=True)
    return records


def record_key(record):
    """Identify the object a history record belongs to: ``(model, pk)``."""
    model = record.instance_type
    return model, getattr(record, model._meta.pk.attname)


def merge_records(records, merge_window=DEFAULT_MERGE_WINDOW):
    """Collapse each object's records from one edit into a single record.

    One edit can write several records for an object: saving a credit writes one, then
    each role add/remove writes another. Records of the same object by the same user,
    all within ``merge_window`` of the group's first record, form a group shown as its
    newest record, with:

    - ``display_history_type``: "-" if the group ends with a deletion, "+" if it starts
      with a creation, otherwise "~";
    - ``diff_base``: the record to diff against -- the object's record before the
      group, or the group's creation record for a new object, so a new credit's roles
      still show; ``None`` when there is nothing to compare with (e.g. the first edit
      of an object created before it was tracked);
    - ``merged_records``: the group's records, oldest first (e.g. to find the review
      that covers any of them).

    Args:
        records: History records, newest first.
        merge_window: How close together an object's records must be to merge.

    Returns:
        The groups' newest records, newest first.
    """
    groups = []  # Oldest first; each group is oldest first.
    latest_group = {}  # (model, pk) -> that object's most recent group so far.
    bases = {}  # id(group) -> the object's record before the group.
    for record in reversed(records):
        key = record_key(record)
        group = latest_group.get(key)
        if (
            group
            and record.history_user_id == group[-1].history_user_id
            # Within the window of the group's first record, so a stream of quick
            # edits can't chain into one long entry.
            and record.history_date - group[0].history_date <= merge_window
        ):
            group.append(record)
            continue
        new_group = [record]
        bases[id(new_group)] = group[-1] if group else None
        latest_group[key] = new_group
        groups.append(new_group)

    merged = []
    for group in groups:
        newest = group[-1]
        if newest.history_type == "-":
            newest.display_history_type = "-"
        elif group[0].history_type == "+":
            newest.display_history_type = "+"
        else:
            newest.display_history_type = "~"
        base = bases[id(group)]
        if base is None and len(group) > 1 and group[0].history_type == "+":
            # A new object: diff against its creation, so e.g. a new credit's roles show.
            base = group[0]
        newest.diff_base = base
        newest.merged_records = group
        merged.append(newest)
    merged.sort(key=lambda record: record.history_date, reverse=True)
    return merged


def attach_merged_deltas(history_list):
    """Set ``record.delta`` to the diff against ``record.diff_base`` (see merge_records).

    Neighbouring records can belong to different objects; ``diff_base`` was found in the
    full, unpaginated timeline, so it can be on another page.
    """
    for record in history_list:
        record.delta = record.diff_against(record.diff_base) if record.diff_base else None


def label_fields(related_histories):
    """Map each child model in ``related_histories`` to its label field (or ``None``)."""
    return {
        child_model: label_field[0] if label_field else None
        for child_model, _fk_name, *label_field in related_histories
    }


def choice_display(field, value):
    """Return the display value of ``value`` for a field with choices, e.g. "Wikipedia"."""
    return dict(field.flatchoices).get(value, value)


#: Relations a model's ``__str__`` reads, loaded with it when names are fetched so each
#: name doesn't cost a query. Keyed by model label, e.g. Issue's name includes its series.
NAME_SELECT_RELATED = {"comicsdb.issue": ("series",), "comicsdb.credits": ("issue", "creator")}


def fetch_names(related_model, ids):
    """Return ``{pk: str(obj)}`` for the ``related_model`` objects with ``ids``, in one
    query.

    Uses the base manager, so a default manager that filters rows can't hide an object
    that still exists (which would then be labelled deleted).
    """
    queryset = related_model._base_manager.filter(pk__in=ids)
    if select := NAME_SELECT_RELATED.get(related_model._meta.label_lower):
        queryset = queryset.select_related(*select)
    return {obj.pk: str(obj) for obj in queryset}


def _from_history(record):
    """The object ``record`` is a version of, built from its tracked fields alone.

    Not ``record.instance``, which queries for the fields history doesn't track (as
    Issue has): a name needs only the tracked ones.
    """
    return record.instance_type(
        **{field.attname: getattr(record, field.attname) for field in record.tracked_fields}
    )


def _last_versions(model, ids):
    """``{pk: object}`` for the ``model`` objects with ``ids``, each built from its last
    history record (``{}`` if ``model`` has no history): for objects since deleted.
    """
    manager_name = getattr(model._meta, "simple_history_manager_attribute", None)
    if not ids or manager_name is None:
        return {}
    history_model = getattr(model, manager_name).model
    pk_attname = model._meta.pk.attname
    records = (
        history_model.objects.filter(**{f"{pk_attname}__in": ids})
        .order_by(pk_attname, "-history_id")
        .distinct(pk_attname)
    )
    return {getattr(record, pk_attname): _from_history(record) for record in records}


def _load_name_relations(model, instances):
    """Cache on ``instances`` the relations ``NAME_SELECT_RELATED`` lists for ``model``,
    and theirs in turn: one query per relation, plus one for the related objects since
    deleted, named as they last were.
    """
    for name in NAME_SELECT_RELATED.get(model._meta.label_lower, ()):
        field = model._meta.get_field(name)
        ids = {getattr(instance, field.attname) for instance in instances} - {None}
        related = field.related_model._base_manager.in_bulk(ids)
        related |= _last_versions(field.related_model, ids - related.keys())
        for instance in instances:
            # One that can't be found stays uncached: reading it raises, and isn't named.
            if (obj := related.get(getattr(instance, field.attname))) is not None:
                field.set_cached_value(instance, obj)
        if related:
            _load_name_relations(field.related_model, list(related.values()))


def record_names(records):
    """Return ``str()`` of the object each history record is a version of, in order, or
    ``None`` for one that can't be named.

    The relations ``NAME_SELECT_RELATED`` lists are loaded once per model and relation,
    not once per record. A related object since deleted, as in a changeset for a deleted
    series or creator, is named as it last was, from its history.
    """
    instances = [_from_history(record) for record in records]
    by_model = defaultdict(list)
    for instance in instances:
        by_model[type(instance)].append(instance)
    for model, group in by_model.items():
        _load_name_relations(model, group)
    names = []
    for instance in instances:
        try:
            names.append(str(instance))
        except ObjectDoesNotExist:
            names.append(None)
    return names


def _try_fetch_names(related_model, ids):
    """``fetch_names``, or ``None`` if the lookup fails (logged), so a database error
    leaves names unresolved instead of failing the history page.
    """
    try:
        return fetch_names(related_model, ids)
    except Exception:
        LOGGER.exception("Could not look up %s names for history", related_model.__name__)
        return None


def prefetch_label_names(history_list, fields_by_model):
    """Map ``model -> {id: name}`` for ForeignKey label fields, one query per model.

    A model whose lookup failed is left out.
    """
    ids_by_model = defaultdict(set)
    for record in history_list:
        label_field = fields_by_model.get(record.instance_type)
        if label_field is None:
            continue
        field = record.instance_type._meta.get_field(label_field)
        value = getattr(record, field.attname)
        if isinstance(field, models.ForeignKey) and value is not None:
            ids_by_model[field.related_model].add(value)
    names = {}
    for related_model, ids in ids_by_model.items():
        if (model_names := _try_fetch_names(related_model, ids)) is not None:
            names[related_model] = model_names
    return names


def label_records(history_list, model, related_histories=()):
    """Set ``record.history_target`` to a label for the object each record belongs to.

    Records of ``model`` itself are labelled with its verbose name; children with their
    verbose name and label (see the module docstring).
    """
    fields_by_model = label_fields(related_histories)
    names = prefetch_label_names(history_list, fields_by_model)
    unlabelled = [
        record
        for record in history_list
        if record.instance_type is not model and record.instance_type not in fields_by_model
    ]
    instance_names = dict(zip(map(id, unlabelled), record_names(unlabelled), strict=True))
    for record in history_list:
        record_model = record.instance_type
        if record_model is model:
            record.history_target = capfirst(record_model._meta.verbose_name)
            continue
        label_field = fields_by_model.get(record_model)
        if label_field is None:
            name = instance_names[id(record)]
        else:
            field = record_model._meta.get_field(label_field)
            value = getattr(record, field.attname)
            if isinstance(field, models.ForeignKey):
                model_names = names.get(field.related_model)
                if value is None:
                    name = None
                elif model_names is None:
                    # The lookup failed: show the id, without claiming it was deleted.
                    name = f"#{value}"
                else:
                    # A deleted object reads "#<id> (deleted)"; one with an empty name,
                    # "#<id>" (the related object's id, as in the change values).
                    name = _resolve_id(model_names, value)
            elif field.choices:
                name = choice_display(field, value)
            else:
                name = value
        pk = getattr(record, record_model._meta.pk.attname)
        record.history_target = f"{capfirst(record_model._meta.verbose_name)}: {name or f'#{pk}'}"


def extract_m2m_ids(field, value):
    """
    Extract IDs from M2M field value.

    Args:
        field: The ``ManyToManyField``
        value: The value (could be a list of dicts with IDs, or other formats)

    Returns:
        List of IDs or None if not applicable
    """
    if not value or not isinstance(value, list):
        return None

    # History stores each link-table row as a dict keyed by the table's columns. The
    # related object's id is under the column pointing at it: "character" for
    # Issue.characters, but "to_issue" for Issue.reprints, which links Issue to itself.
    related_key = field.m2m_reverse_field_name()
    ids = []
    for item in value:
        if isinstance(item, dict):
            if related_key in item:
                ids.append(item[related_key])
        elif isinstance(item, int):
            ids.append(item)

    return ids if ids else None


def get_field(model, field_name, field_class):
    """Return ``model``'s field ``field_name`` if it is a ``field_class``, else ``None``."""
    if not model:
        return None
    try:
        field = model._meta.get_field(field_name)
    except Exception:  # noqa: BLE001
        return None
    return field if isinstance(field, field_class) else None


def _fk_ids(_field, value):
    """Return the FK id in ``value`` as a list, or ``None``."""
    return [value] if isinstance(value, int) else None


def _prefetch_related_names(history_list, field_class, extract_ids):
    """
    Fetch the names of related objects referenced by the deltas, one query per model.

    Args:
        history_list: List of history records with delta information
        field_class: ``models.ForeignKey`` or ``models.ManyToManyField``
        extract_ids: ``(field, value) -> list of ids | None``

    Returns:
        Dict mapping (model_class, field_name) -> {id: name}
    """
    ids_by_field = defaultdict(set)
    for record in history_list:
        if not record.delta or not record.delta.changes:
            continue
        for change in record.delta.changes:
            field = get_field(record.instance_type, change.field, field_class)
            if field is None:
                continue
            for value in (change.old, change.new):
                if ids := extract_ids(field, value):
                    ids_by_field[(field.related_model, change.field)].update(ids)

    # A field whose lookup fails gets no entry, so its ids are shown as stored rather
    # than as deleted (see _resolve_id).
    cache = {}
    for (related_model, field_name), ids in ids_by_field.items():
        if (names := _try_fetch_names(related_model, ids)) is not None:
            cache[(related_model, field_name)] = names
    return cache


def prefetch_fk_names(history_list):
    """Map (model_class, field_name) -> {id: name} for ForeignKey ids in the deltas."""
    return _prefetch_related_names(history_list, models.ForeignKey, _fk_ids)


def prefetch_m2m_names(history_list):
    """Map (model_class, field_name) -> {id: name} for many-to-many ids in the deltas."""
    return _prefetch_related_names(history_list, models.ManyToManyField, extract_m2m_ids)


def deleted_label(id_):
    """Label for a related object that no longer exists, e.g. "#12 (deleted)"."""
    return _("#%(id)s (deleted)") % {"id": id_}


def _resolve_id(names, id_):
    """Return the name of the object with ``id_`` from a field's prefetched ``names``.

    An id missing from ``names`` is labelled deleted, and an object with an empty name
    is shown as "#<id>". ``names`` is ``None`` when the field's lookup failed; the id is
    then returned as stored.
    """
    if names is None:
        return id_
    if id_ not in names:
        return deleted_label(id_)
    return names[id_] or f"#{id_}"


def resolve_m2m_value(model, field_name, value, m2m_cache):
    """
    Convert many-to-many field IDs to their string representations using cache.

    Args:
        model: The model the field belongs to
        field_name: The name of the field
        value: The value (could be a list of dicts with IDs, or other formats)
        m2m_cache: Prefetched cache of M2M object names

    Returns:
        A formatted string with object names instead of IDs, or the original
        value if it can't be resolved. An object deleted since shows as
        "#<id> (deleted)", so a removal still reads as a change.
    """
    field = get_field(model, field_name, models.ManyToManyField)
    ids = extract_m2m_ids(field, value) if field is not None else None
    if not ids:
        return value

    names = m2m_cache.get((field.related_model, field_name))
    if names is None:
        return value
    # Maintain the order from the original IDs list
    return ", ".join(str(_resolve_id(names, id_)) for id_ in ids)


def resolve_fk_value(model, field_name, value, fk_cache):
    """
    Convert foreign key field ID to its string representation using cache.

    Args:
        model: The model the field belongs to
        field_name: The name of the field
        value: The value (should be an integer ID)
        fk_cache: Prefetched cache of FK object names

    Returns:
        The object name string, "#<id> (deleted)" for an object deleted since, or the
        original value if not resolvable
    """
    field = get_field(model, field_name, models.ForeignKey)
    if field is None or not isinstance(value, int):
        return value
    return _resolve_id(fk_cache.get((field.related_model, field_name)), value)


def resolve_choice_value(model, field_name, value):
    """Replace a choices field's stored value (e.g. "W") with its display value."""
    field = get_field(model, field_name, models.Field)
    if field is None or not field.choices:
        return value
    return choice_display(field, value)


def resolve_change(model, change, fk_cache, m2m_cache):
    """Return ``change`` with FK and M2M ids, and choice values, replaced by names."""
    resolved_old = resolve_fk_value(model, change.field, change.old, fk_cache)
    resolved_new = resolve_fk_value(model, change.field, change.new, fk_cache)
    resolved_old = resolve_m2m_value(model, change.field, resolved_old, m2m_cache)
    resolved_new = resolve_m2m_value(model, change.field, resolved_new, m2m_cache)
    resolved_old = resolve_choice_value(model, change.field, resolved_old)
    resolved_new = resolve_choice_value(model, change.field, resolved_new)
    if resolved_old == change.old and resolved_new == change.new:
        return change
    return replace(change, old=resolved_old, new=resolved_new)


def resolve_deltas(history_list):
    """Replace ids and choice codes in each record's ``delta`` with names.

    FK and M2M names are fetched in batches, one query per related model.
    """
    fk_cache = prefetch_fk_names(history_list)
    m2m_cache = prefetch_m2m_names(history_list)
    for record in history_list:
        if record.delta and record.delta.changes:
            changes = [
                resolve_change(record.instance_type, change, fk_cache, m2m_cache)
                for change in record.delta.changes
            ]
            record.delta = replace(record.delta, changes=changes)


def describe_records(history_list, model, related_histories=()):
    """Prepare merged records for display: attach deltas, labels and resolved names.

    Args:
        history_list: Records returned by ``merge_records`` (e.g. one page of them).
        model: The model whose history this is; its own records get a plain label.
        related_histories: The child entries the records were collected with.
    """
    attach_merged_deltas(history_list)
    label_records(history_list, model, related_histories)
    resolve_deltas(history_list)

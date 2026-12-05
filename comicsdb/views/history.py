from collections import defaultdict
from dataclasses import replace
from datetime import timedelta

from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.utils.text import capfirst
from django.utils.translation import gettext as _
from django.views.generic import ListView

from comicsdb.models.attribution import Attribution

#: ``related_histories`` entry for the source attributions every catalog model can have.
ATTRIBUTION_HISTORY = (Attribution, "content_object", "source")


class HistoryListView(LoginRequiredMixin, ListView):
    """Generic view to display edit history for models with django-simple-history."""

    template_name = "comicsdb/history_list.html"
    paginate_by = 25
    context_object_name = "history_list"
    #: ``(child_model, fk_name)`` or ``(child_model, fk_name, label_field)`` entries whose
    #: history is merged into this object's timeline, e.g. ``[(Credits, "issue", "creator")]``.
    #: ``fk_name`` may name a ForeignKey or a GenericForeignKey. ``label_field`` names the
    #: field shown in a child's label (a ForeignKey shows the related object's name, a
    #: field with choices its display value); without it the label is ``str(child)``.
    #: Child models must be tracked by django-simple-history.
    related_histories = ()
    #: In merged timelines, an object's records by the same user this close together are
    #: shown as one change, e.g. a credit's save followed by its role updates.
    merge_window = timedelta(seconds=5)

    def setup(self, request, *args, **kwargs):
        """Initialize attributes shared by all view methods."""
        super().setup(request, *args, **kwargs)
        # Cache the object to avoid duplicate queries
        self.obj = self.model.objects.get(slug=self.kwargs["slug"])

    def get_queryset(self):
        """Get the history for the object with optimized queries.

        With ``related_histories`` this is a list merging the object's history with its
        children's (deleted children included), newest first.
        """
        # Use select_related to avoid N+1 queries on history_user
        queryset = self.obj.history.select_related("history_user").all()
        if not self.related_histories:
            return queryset
        records = list(queryset)
        for child_model, fk_name, *_label_field in self.related_histories:
            records.extend(
                child_model.history.select_related("history_user").filter(
                    **self._child_filter(child_model, fk_name)
                )
            )
        records.sort(key=lambda record: record.history_date, reverse=True)
        return self._merge_records(records)

    def _child_filter(self, child_model, fk_name):
        """Filter kwargs selecting ``child_model`` history that belongs to this object.

        ``fk_name`` is a ForeignKey to this object, or a GenericForeignKey (e.g.
        Attribution's ``content_object``), which is matched on content type and object id.
        """
        field = child_model._meta.get_field(fk_name)
        if isinstance(field, GenericForeignKey):
            content_type = ContentType.objects.get_for_model(self.model)
            return {f"{field.ct_field}_id": content_type.pk, field.fk_field: self.obj.pk}
        return {f"{fk_name}_id": self.obj.pk}

    def _merge_records(self, records):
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
          of an object created before it was tracked).

        Args:
            records: History records, newest first.

        Returns:
            The groups' newest records, newest first.
        """
        groups = []  # Oldest first; each group is oldest first.
        latest_group = {}  # (model, pk) -> that object's most recent group so far.
        bases = {}  # id(group) -> the object's record before the group.
        for record in reversed(records):
            key = self._record_key(record)
            group = latest_group.get(key)
            if (
                group
                and record.history_user_id == group[-1].history_user_id
                # Within the window of the group's first record, so a stream of quick
                # edits can't chain into one long entry.
                and record.history_date - group[0].history_date <= self.merge_window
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
            merged.append(newest)
        merged.sort(key=lambda record: record.history_date, reverse=True)
        return merged

    @staticmethod
    def _record_key(record):
        """Identify the object a history record belongs to: ``(model, pk)``."""
        model = record.instance_type
        return model, getattr(record, model._meta.pk.attname)

    def _label_fields(self):
        """Map each child model in ``related_histories`` to its label field (or ``None``)."""
        return {
            child_model: label_field[0] if label_field else None
            for child_model, _fk_name, *label_field in self.related_histories
        }

    @staticmethod
    def _prefetch_label_names(history_list, label_fields):
        """Map ``(model, id) -> name`` for ForeignKey label fields, one query per model."""
        ids_by_model = defaultdict(set)
        for record in history_list:
            label_field = label_fields.get(record.instance_type)
            if label_field is None:
                continue
            field = record.instance_type._meta.get_field(label_field)
            if isinstance(field, models.ForeignKey):
                ids_by_model[field.related_model].add(getattr(record, field.attname))
        return {
            (related_model, obj.pk): str(obj)
            for related_model, ids in ids_by_model.items()
            for obj in related_model.objects.filter(pk__in=ids)
        }

    def _label_records(self, history_list):
        """Set ``record.history_target`` to a label for the object each record belongs to."""
        label_fields = self._label_fields()
        names = self._prefetch_label_names(history_list, label_fields)
        for record in history_list:
            model = record.instance_type
            if model is self.model:
                record.history_target = capfirst(model._meta.verbose_name)
                continue
            label_field = label_fields.get(model)
            if label_field is None:
                name = str(record.instance)
            else:
                field = model._meta.get_field(label_field)
                value = getattr(record, field.attname)
                if isinstance(field, models.ForeignKey):
                    # The related object may have been deleted since.
                    name = names.get((field.related_model, value)) or (
                        _("#%(id)s (deleted)") % {"id": value}
                    )
                elif field.choices:
                    name = dict(field.flatchoices).get(value, value)
                else:
                    name = value
            pk = getattr(record, model._meta.pk.attname)
            record.history_target = f"{capfirst(model._meta.verbose_name)}: {name or f'#{pk}'}"

    def _extract_m2m_ids(self, field_name, value):
        """
        Extract IDs from M2M field value.

        Args:
            field_name: The name of the field
            value: The value (could be a list of dicts with IDs, or other formats)

        Returns:
            List of IDs or None if not applicable
        """
        if not value or not isinstance(value, list):
            return None

        ids = []
        for item in value:
            if isinstance(item, dict):
                # Find the key that corresponds to the related model's ID
                related_field_name = field_name.rstrip("s")  # Simple pluralization removal
                if related_field_name in item:
                    ids.append(item[related_field_name])
            elif isinstance(item, int):
                ids.append(item)

        return ids if ids else None

    def _get_field(self, field_name, field_class, model=None):
        """Return ``model``'s field ``field_name`` if it is a ``field_class``, else ``None``.

        ``model`` defaults to the view's model.
        """
        model = model or self.model
        if not model:
            return None
        try:
            field = model._meta.get_field(field_name)
        except Exception:  # noqa: BLE001
            return None
        return field if isinstance(field, field_class) else None

    @staticmethod
    def _fk_ids(_field_name, value):
        """Return the FK id in ``value`` as a list, or ``None``."""
        return [value] if isinstance(value, int) else None

    def _prefetch_related_names(self, history_list, field_class, extract_ids):
        """
        Fetch the names of related objects referenced by the deltas, one query per model.

        Args:
            history_list: List of history records with delta information
            field_class: ``models.ForeignKey`` or ``models.ManyToManyField``
            extract_ids: ``(field_name, value) -> list of ids | None``

        Returns:
            Dict mapping (model_class, field_name) -> {id: name}
        """
        ids_by_field = defaultdict(set)
        for record in history_list:
            if not record.delta or not record.delta.changes:
                continue
            for change in record.delta.changes:
                field = self._get_field(change.field, field_class, record.instance_type)
                if field is None:
                    continue
                for value in (change.old, change.new):
                    if ids := extract_ids(change.field, value):
                        ids_by_field[(field.related_model, change.field)].update(ids)

        cache = {}
        for (related_model, field_name), ids in ids_by_field.items():
            try:
                objects = related_model.objects.filter(id__in=ids)
                cache[(related_model, field_name)] = {obj.id: str(obj) for obj in objects}
            except Exception:  # noqa: BLE001
                cache[(related_model, field_name)] = {}
        return cache

    def _prefetch_fk_names(self, history_list):
        """Map (model_class, field_name) -> {id: name} for ForeignKey ids in the deltas."""
        return self._prefetch_related_names(history_list, models.ForeignKey, self._fk_ids)

    def _prefetch_m2m_names(self, history_list):
        """Map (model_class, field_name) -> {id: name} for many-to-many ids in the deltas."""
        return self._prefetch_related_names(
            history_list, models.ManyToManyField, self._extract_m2m_ids
        )

    def _resolve_m2m_value(self, field_name, value, m2m_cache, model=None):
        """
        Convert many-to-many field IDs to their string representations using cache.

        Args:
            field_name: The name of the field
            value: The value (could be a list of dicts with IDs, or other formats)
            m2m_cache: Prefetched cache of M2M object names
            model: The model the field belongs to (default: the view's model)

        Returns:
            A formatted string with object names instead of IDs, or the original
            value if it can't be resolved
        """
        field = self._get_field(field_name, models.ManyToManyField, model)
        ids = self._extract_m2m_ids(field_name, value) if field is not None else None
        if not ids:
            return value

        # Maintain the order from the original IDs list
        id_to_name = m2m_cache.get((field.related_model, field_name), {})
        names = [id_to_name[id_] for id_ in ids if id_ in id_to_name]
        return ", ".join(names) if names else value

    def _resolve_fk_value(self, field_name, value, fk_cache, model=None):
        """
        Convert foreign key field ID to its string representation using cache.

        Args:
            field_name: The name of the field
            value: The value (should be an integer ID)
            fk_cache: Prefetched cache of FK object names
            model: The model the field belongs to (default: the view's model)

        Returns:
            The object name string or the original value if not resolvable
        """
        field = self._get_field(field_name, models.ForeignKey, model)
        if field is None or not isinstance(value, int):
            return value
        return fk_cache.get((field.related_model, field_name), {}).get(value, value)

    def _get_next_record(self, page_obj, history_list):
        """Return the record just after this page (to diff the page's last record against)."""
        if not (page_obj and page_obj.has_next() and history_list):
            return None
        # Index instead of paginating again, to avoid an expensive count() query.
        try:
            return self.get_queryset()[page_obj.number * self.paginate_by]
        except IndexError, AttributeError:
            return None

    @staticmethod
    def _attach_deltas(history_list, next_record):
        """Set ``record.delta`` to the diff against the previous (older) record.

        The page's last record is diffed against ``next_record`` (the first record
        of the next page), or gets no delta if there isn't one.
        """
        for i, record in enumerate(history_list):
            older = history_list[i + 1] if i + 1 < len(history_list) else next_record
            record.delta = record.diff_against(older) if older else None

    @staticmethod
    def _attach_merged_deltas(history_list):
        """Set ``record.delta`` to the diff against ``record.diff_base`` (see _merge_records).

        Used for merged timelines, where neighbouring records can belong to different
        objects; ``diff_base`` was found in the full, unpaginated timeline, so it can be on
        another page.
        """
        for record in history_list:
            record.delta = record.diff_against(record.diff_base) if record.diff_base else None

    def _resolve_change(self, change, fk_cache, m2m_cache, model=None):
        """Return ``change`` with FK and M2M ids in old/new replaced by object names."""
        resolved_old = self._resolve_fk_value(change.field, change.old, fk_cache, model)
        resolved_new = self._resolve_fk_value(change.field, change.new, fk_cache, model)
        resolved_old = self._resolve_m2m_value(change.field, resolved_old, m2m_cache, model)
        resolved_new = self._resolve_m2m_value(change.field, resolved_new, m2m_cache, model)
        if resolved_old == change.old and resolved_new == change.new:
            return change
        return replace(change, old=resolved_old, new=resolved_new)

    def get_context_data(self, **kwargs):
        """
        Add the object and delta information to the context.
        Computing deltas only for the current page is more efficient.
        """
        context = super().get_context_data(**kwargs)
        context["object"] = self.obj
        context["model_name"] = self.model._meta.verbose_name

        context["has_related_history"] = bool(self.related_histories)

        history_list = list(context["history_list"])
        if self.related_histories:
            self._attach_merged_deltas(history_list)
            self._label_records(history_list)
        else:
            next_record = self._get_next_record(context.get("page_obj"), history_list)
            self._attach_deltas(history_list, next_record)
            for record in history_list:
                record.display_history_type = record.history_type

        # Prefetch all FK and M2M names in batch to avoid N+1 queries
        fk_cache = self._prefetch_fk_names(history_list)
        m2m_cache = self._prefetch_m2m_names(history_list)
        for record in history_list:
            if record.delta and record.delta.changes:
                changes = [
                    self._resolve_change(change, fk_cache, m2m_cache, record.instance_type)
                    for change in record.delta.changes
                ]
                record.delta = replace(record.delta, changes=changes)

        context["history_list"] = history_list
        return context

from functools import partial

from django.conf import settings
from django.db.models.fields.related import lazy_related_operation
from django.db.models.signals import post_delete, pre_delete
from simple_history.models import HistoricalRecords

from comicsdb.m2m_changes import changed_pks, linked_pks

_PENDING_ATTR = "_symmetrical_history_pks"
_RELATED_DELETE_ATTR = "_m2m_history_related_delete_pks"
#: On a delete's ``origin``: the links it removes that aren't recorded yet.
_UNRECORDED_ATTR = "_m2m_history_unrecorded_links"
#: On an owner being recorded: links to list although their rows are gone.
_STILL_LINKED_ATTR = "_m2m_history_still_linked"


def _history_enabled(instance):
    return getattr(settings, "SIMPLE_HISTORY_ENABLED", True) and not hasattr(
        instance, "skip_history_when_saving"
    )


def _note_links(field, instance, origin, using):
    """Note on ``origin`` (what ``delete()`` was called on) the rows of M2M ``field``
    linking its owners to ``instance``, which is about to be deleted.

    Django removes the link rows of everything a delete covers before it sends the first
    ``post_delete``. Without this, the first record written on an owner would show all of
    its unlinks, and the others' none, so each couldn't be reviewed or reverted with the
    object whose deletion caused it.
    """
    if origin is None:
        return
    noted = origin.__dict__.setdefault(_UNRECORDED_ATTR, {}).setdefault(field, {})
    source, target = f"{field.m2m_field_name()}_id", f"{field.m2m_reverse_field_name()}_id"
    rows = field.remote_field.through._default_manager.using(using)
    for row in rows.filter(**{target: instance.pk}).values("id", source, target):
        noted.setdefault(row[source], {})[instance.pk] = row


def _take_still_linked(field, instance, origin):
    """``{owner pk: (field, [link rows])}``: the noted links to objects whose own ``post_delete``
    is still to come, now that ``instance``'s has."""
    noted = getattr(origin, "__dict__", {}).get(_UNRECORDED_ATTR, {}).get(field, {})
    still_linked = {}
    for owner_pk, rows in list(noted.items()):
        if rows.pop(instance.pk, None) is None:
            continue
        if rows:
            still_linked[owner_pk] = field, list(rows.values())
        else:
            del noted[owner_pk]
    return still_linked


class M2MHistoricalRecords(HistoricalRecords):
    """HistoricalRecords that records reverse-side M2M changes on the field's owners.

    django-simple-history records an M2M change on the object it was made through.
    For a change made from the reverse side of a tracked field, e.g.
    ``arc.issues.add(issue)`` for ``Issue.arcs``, that's the related object: the Arc
    got a record and the issue none, so the issue's next unrelated save showed the
    link as made in that edit (#720). If the related model has no history (``Role``
    for ``Credits.role``), the change failed instead. Deleting a related object
    (an Arc) removes its links with no ``m2m_changed`` at all, so the owners got no
    record either.

    This records a reverse-side change, and the deletion of a related object, on
    each owner actually linked or unlinked, with the related object's user, change
    reason and date, and none on the related object, whose own fields didn't change.

    When one delete removes several objects linked to the same owner, each gets its own
    record on the owner, showing only its own unlink (see ``_note_links``).

    Notes:

    - Whether history is skipped is decided by the related object: its
      ``skip_history_when_saving`` (and ``SIMPLE_HISTORY_ENABLED``) is checked, not
      the owners'. The owners are loaded fresh from the database, so a flag set on
      an owner instance in memory has no effect here.
    - Each owner gets a full history record, including a snapshot of every tracked
      M2M field (five for an Issue). A reverse-side change or deletion touching
      thousands of owners, e.g. ``universe.issues.add(*issues)`` or deleting a
      character in thousands of issues, writes all of them in one transaction.
    """

    def finalize(self, sender, **kwargs):
        super().finalize(sender, **kwargs)
        if sender is not self.cls:
            return
        for field in self.get_m2m_fields_from_model(sender):
            if not field.remote_field.symmetrical:
                # The related model may not be loaded yet.
                lazy_related_operation(
                    self._watch_related_deletes, sender, field.remote_field.model, field=field
                )

    def _watch_related_deletes(self, owner, related, *, field):
        uid = f"m2m_history_{owner._meta.label_lower}_{field.name}"
        pre_delete.connect(
            partial(self._related_pre_delete, field=field),
            sender=related,
            weak=False,
            dispatch_uid=f"{uid}_pre_delete",
        )
        post_delete.connect(
            partial(self._related_post_delete, field=field, owner=owner),
            sender=related,
            weak=False,
            dispatch_uid=f"{uid}_post_delete",
        )

    def _related_pre_delete(self, instance, field, using=None, origin=None, **kwargs):
        if not _history_enabled(instance):
            return
        # Deleting the related object cascades to the link rows without an
        # m2m_changed, so note its owners while the rows are still there.
        pending = instance.__dict__.setdefault(_RELATED_DELETE_ATTR, {})
        pending[field] = linked_pks(field.remote_field.through, instance, True, using=using)
        _note_links(field, instance, origin, using)

    def _related_post_delete(self, instance, field, owner, using=None, origin=None, **kwargs):
        owner_pks = instance.__dict__.get(_RELATED_DELETE_ATTR, {}).pop(field, None)
        if owner_pks and _history_enabled(instance):
            still_linked = _take_still_linked(field, instance, origin)
            self._record_on(instance, owner, owner_pks, using, still_linked)

    def m2m_changed(self, instance, action, attr, pk_set, reverse, **kwargs):
        if not reverse:
            super().m2m_changed(instance, action, attr, pk_set, reverse, **kwargs)
            return
        if not _history_enabled(instance):
            return
        owner_pks = changed_pks(
            "history_reverse",
            instance=instance,
            action=action,
            reverse=reverse,
            pk_set=pk_set,
            **kwargs,
        )
        if owner_pks:
            self._record_on(instance, kwargs["model"], owner_pks, kwargs.get("using"))

    def _record_on(self, instance, model, pks, using, still_linked=None):
        """Save a history record on each ``model`` object in ``pks``, as part of the
        change made through ``instance``. ``still_linked`` gives link rows to
        list as well, by object pk (see ``_take_still_linked``)."""
        history_user = self.get_history_user(instance)
        change_reason = self.get_change_reason_for_object(instance, "~", using)
        history_date = getattr(instance, "_history_date", None)
        for obj in model._default_manager.using(using).filter(pk__in=pks):
            obj._history_user = history_user
            obj._change_reason = change_reason
            if history_date is not None:
                obj._history_date = history_date
            # Lets post_create_historical_record receivers tell this record, a side effect
            # of an edit made through ``instance``, from an edit of ``obj`` itself.
            obj._history_cause = instance
            if still_linked and obj.pk in still_linked:
                setattr(obj, _STILL_LINKED_ATTR, still_linked[obj.pk])
            self.create_historical_record(obj, "~", using=using)

    def create_historical_record_m2ms(self, history_instance, instance):
        super().create_historical_record_m2ms(history_instance, instance)
        field, rows = instance.__dict__.pop(_STILL_LINKED_ATTR, (None, ()))
        if rows:
            m2m_model = self.m2m_models[field]
            m2m_model.objects.bulk_create(
                [m2m_model(history=history_instance, **row) for row in rows]
            )


class SymmetricalHistoricalRecords(M2MHistoricalRecords):
    """HistoricalRecords that also records the other side of a symmetrical M2M change.

    ``ManyToManyField("self")`` (``Issue.reprints``, ``Series.associated``) is
    symmetrical: ``a.reprints.add(b)`` also links ``b`` to ``a``. But Django sends
    ``m2m_changed`` only for ``a``, and deleting ``a`` removes the link with no
    ``m2m_changed`` at all, so django-simple-history records the change only in
    ``a``'s history. ``b``'s history would then miss it, and ``b``'s next unrelated
    save would show the link as made in that edit, by that editor.

    This saves a history record on each object linked or unlinked as well, with the
    same user, change reason and date as the edited object's record.
    """

    def m2m_changed(self, instance, action, attr, pk_set, reverse, **kwargs):
        super_args = (instance, action, attr, pk_set, reverse)
        if reverse or not _history_enabled(instance):
            super().m2m_changed(*super_args, **kwargs)
            return

        field = instance._meta.get_field(attr)
        if not field.remote_field.symmetrical:
            super().m2m_changed(*super_args, **kwargs)
            return

        using = kwargs.get("using")
        if action == "post_add" and pk_set:
            # Django inserts the mirror rows (other -> instance) only after post_add
            # has been sent. Insert them now so the other objects' snapshots include
            # the link; Django then finds them present and skips them.
            through = field.remote_field.through
            through.objects.using(using).bulk_create(
                [
                    through(
                        **{
                            f"{field.m2m_field_name()}_id": pk,
                            f"{field.m2m_reverse_field_name()}_id": instance.pk,
                        }
                    )
                    for pk in pk_set
                ],
                ignore_conflicts=True,
            )
        other_pks = changed_pks(
            "history", instance=instance, action=action, reverse=reverse, pk_set=pk_set, **kwargs
        )

        super().m2m_changed(*super_args, **kwargs)

        if other_pks is not None:
            self._record_other_side(instance, field, other_pks, using)

    def pre_delete(self, instance, origin=None, **kwargs):
        super().pre_delete(instance, origin=origin, **kwargs)
        if not _history_enabled(instance):
            return
        # Deleting the object cascades to the link rows without an m2m_changed, so
        # note what it is linked to while the rows are still there.
        using = kwargs.get("using")
        instance.__dict__[_PENDING_ATTR] = {
            field.name: set(getattr(instance, field.name).using(using).values_list("pk", flat=True))
            for field in self._symmetrical_fields(type(instance))
        }
        for field in self._symmetrical_fields(type(instance)):
            _note_links(field, instance, origin, using)

    def post_delete(self, instance, using=None, origin=None, **kwargs):
        super().post_delete(instance, using=using, origin=origin, **kwargs)
        pending = instance.__dict__.pop(_PENDING_ATTR, {})
        if not _history_enabled(instance):
            return
        for field in self._symmetrical_fields(type(instance)):
            still_linked = _take_still_linked(field, instance, origin)
            self._record_other_side(instance, field, pending.get(field.name), using, still_linked)

    def _symmetrical_fields(self, model):
        return [
            field
            for field in self.get_m2m_fields_from_model(model)
            if field.remote_field.symmetrical
        ]

    def _record_other_side(self, instance, field, other_pks, using, still_linked=None):
        """Save a history record on each object in ``other_pks``, as part of the
        change made through ``instance``."""
        # An object linked to itself was already recorded as the edited object.
        other_pks = set(other_pks or ()) - {instance.pk}
        if not other_pks:
            return

        self._record_on(instance, field.related_model, other_pks, using, still_linked)

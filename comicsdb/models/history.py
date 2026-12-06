from django.conf import settings
from simple_history.models import HistoricalRecords

_PENDING_ATTR = "_symmetrical_history_pks"


def _history_enabled(instance):
    return getattr(settings, "SIMPLE_HISTORY_ENABLED", True) and not hasattr(
        instance, "skip_history_when_saving"
    )


class SymmetricalHistoricalRecords(HistoricalRecords):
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
        related = getattr(instance, attr).using(using)
        pending = instance.__dict__.setdefault(_PENDING_ATTR, {})
        if action == "pre_remove":
            # pk_set holds every pk passed to remove(), linked or not.
            pending[attr] = set(related.filter(pk__in=pk_set).values_list("pk", flat=True))
        elif action == "pre_clear":
            # pk_set is None for a clear, so note what is linked before it goes.
            pending[attr] = set(related.values_list("pk", flat=True))
        elif action == "post_add" and pk_set:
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

        super().m2m_changed(*super_args, **kwargs)

        if action == "post_add":
            other_pks = pk_set
        elif action in ("post_remove", "post_clear"):
            other_pks = pending.pop(attr, None)
        else:
            return
        self._record_other_side(instance, field, other_pks, using)

    def pre_delete(self, instance, **kwargs):
        super().pre_delete(instance, **kwargs)
        if not _history_enabled(instance):
            return
        # Deleting the object cascades to the link rows without an m2m_changed, so
        # note what it is linked to while the rows are still there.
        using = kwargs.get("using")
        instance.__dict__[_PENDING_ATTR] = {
            field.name: set(getattr(instance, field.name).using(using).values_list("pk", flat=True))
            for field in self._symmetrical_fields(type(instance))
        }

    def post_delete(self, instance, using=None, **kwargs):
        super().post_delete(instance, using=using, **kwargs)
        pending = instance.__dict__.pop(_PENDING_ATTR, {})
        if not _history_enabled(instance):
            return
        for field in self._symmetrical_fields(type(instance)):
            self._record_other_side(instance, field, pending.get(field.name), using)

    def _symmetrical_fields(self, model):
        return [
            field
            for field in self.get_m2m_fields_from_model(model)
            if field.remote_field.symmetrical
        ]

    def _record_other_side(self, instance, field, other_pks, using):
        """Save a history record on each object in ``other_pks``, as part of the
        change made through ``instance``."""
        # An object linked to itself was already recorded as the edited object.
        other_pks = set(other_pks or ()) - {instance.pk}
        if not other_pks:
            return

        history_user = self.get_history_user(instance)
        change_reason = self.get_change_reason_for_object(instance, "~", using)
        history_date = getattr(instance, "_history_date", None)
        others = field.related_model._default_manager.using(using).filter(pk__in=other_pks)
        for other in others:
            other._history_user = history_user
            other._change_reason = change_reason
            if history_date is not None:
                other._history_date = history_date
            self.create_historical_record(other, "~", using=using)

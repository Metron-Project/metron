"""Undo a live changeset: put every object it touched back as it was before.

For each object the changeset changed, the fields it changed are set back to their values
in the object's last history record before the changeset (its base), and the M2M links it
added or removed are removed or added back. Changes other edits made since are kept: a
revert is refused only when one of them changed the same field or link (see
``ObjectChanges.conflicts``). An object the changeset deleted is recreated from its base,
and one it created is deleted.

The writes are made as the reviewer, with the change reason ``Reverted in review #<id>``.
"""

import logging
from collections import Counter, defaultdict

from django.db import DatabaseError, router, transaction
from django.db.models import (
    CASCADE,
    DO_NOTHING,
    PROTECT,
    RESTRICT,
    FileField,
    ManyToManyField,
    ProtectedError,
    RestrictedError,
)
from django.db.models.deletion import Collector
from django.utils.translation import gettext as _, ngettext

from comicsdb import history_diff
from moderation import diff
from moderation.context import suppress_changesets

LOGGER = logging.getLogger(__name__)

#: Fields a revert leaves as they are: who made the object and when are kept, and
#: ``edited_by`` is set to the reviewer.
KEPT_FIELDS = frozenset({"created_on", "created_by", "edited_by"})


#: Postgres errors from rows locked by another transaction, not from the data:
#: deadlock_detected, serialization_failure and lock_not_available.
LOCK_CONFLICT_CODES = frozenset({"40P01", "40001", "55P03"})


def is_lock_conflict(exc):
    """Whether the ``DatabaseError`` ``exc`` came from a lock conflict, e.g. a deadlock."""
    cause = exc.__cause__
    code = getattr(cause, "sqlstate", None) or getattr(cause, "pgcode", None)
    return code in LOCK_CONFLICT_CODES


class RevertRefusedError(Exception):
    """The changeset can't be reverted; the message says why, for the reviewer."""


def change_reason(changeset):
    return f"Reverted in review #{changeset.pk}"


def _describe(changes):
    return f"{changes.model._meta.verbose_name} #{changes.pk}"


def _deleted_elsewhere(changes, keys):
    """What deleting ``changes``'s object would also delete outside the changeset, as
    ``{verbose_name_plural: count}``.

    Raises:
        RevertRefusedError: The delete is protected or restricted.
    """
    obj = changes.model._base_manager.filter(pk=changes.pk).first()
    if obj is None:
        return {}
    collector = Collector(using=router.db_for_write(changes.model), origin=obj)
    try:
        collector.collect([obj])
    except (ProtectedError, RestrictedError) as exc:
        raise RevertRefusedError(
            _("%(object)s can't be deleted, because other records depend on it.")
            % {"object": _describe(changes)}
        ) from exc
    found = Counter()
    batches = [(model, instances) for model, instances in collector.data.items()]
    batches += [(queryset.model, queryset) for queryset in collector.fast_deletes]
    for model, instances in batches:
        for instance in instances:
            if model._meta.auto_created:
                # A link row belongs to the object whose M2M field it is in: the deleted
                # object's own links go with it, but another object's link to it, e.g. an
                # issue's link to a created character, is that object's data.
                owner = _link_owner(model, instance)
                if owner not in keys:
                    found[
                        _("links from %(models)s")
                        % {"models": str(owner[0]._meta.verbose_name_plural).lower()}
                    ] += 1
            elif (model, instance.pk) not in keys:
                found[str(model._meta.verbose_name_plural)] += 1
    # Objects a SET_NULL (or SET_DEFAULT, SET) relation would unlink, e.g. the series of
    # a created imprint another editor has since put series in: written without history.
    for (field, _value), batches in collector.field_updates.items():
        for batch in batches:
            for instance in batch:
                if (field.model, instance.pk) not in keys:
                    found[
                        _("links from %(models)s")
                        % {"models": str(field.model._meta.verbose_name_plural).lower()}
                    ] += 1
    return found


def _link_owner(through, row):
    """``(model, pk)`` of the object whose M2M field the link ``row`` is in."""
    owner_model = through._meta.auto_created
    m2m_field = next(
        f for f in owner_model._meta.local_many_to_many if f.remote_field.through is through
    )
    return owner_model, getattr(row, f"{m2m_field.m2m_field_name()}_id")


def check_revertible(objects):
    """Raise ``RevertRefusedError`` if any object can't be put back as it was."""
    conflicted = [changes for changes in objects if changes.conflicted]
    if conflicted:
        raise RevertRefusedError(
            _(
                "%(objects)s has been changed since by another edit to the same fields, so "
                "it can't be reverted."
            )
            % {"objects": ", ".join(_describe(changes) for changes in conflicted)}
        )
    keys = {(changes.model, changes.pk) for changes in objects}
    for changes in objects:
        if changes.net_unchanged:
            continue
        if changes.created:
            if elsewhere := _deleted_elsewhere(changes, keys):
                raise RevertRefusedError(
                    _(
                        "Deleting %(object)s would also delete records the change didn't "
                        "make: %(records)s."
                    )
                    % {
                        "object": _describe(changes),
                        "records": ", ".join(
                            f"{count} {name}" for name, count in sorted(elsewhere.items())
                        ),
                    }
                )
        # Without an earlier record there is nothing to restore from, which matters only
        # when there is something to restore: e.g. not for the other side of a link whose
        # history begins with it, undone with the root's side.
        elif changes.base is None and (changes.changes or changes.deleted):
            raise RevertRefusedError(
                _("%(object)s has no earlier version to restore.") % {"object": _describe(changes)}
            )


def _mark(obj, reviewer, reason):
    obj._history_user = reviewer
    obj._change_reason = reason


def _delete(changes, reviewer, reason):
    obj = changes.model._base_manager.filter(pk=changes.pk).first()
    if obj is None:
        return
    _mark(obj, reviewer, reason)
    obj.delete()


def _restore_field(obj, field, changes, recreating, warnings):
    """Set ``obj``'s ``field`` back to its value in ``changes.base``.

    A file field keeps its current value (none, for a recreated object) if the earlier
    file has since been deleted, e.g. replaced before the review system kept files for
    reverts.
    """
    old_value = getattr(changes.base, field.attname)
    if isinstance(field, FileField):
        current = "" if recreating else getattr(obj, field.attname).name or ""
        if old_value and old_value != current and not field.storage.exists(old_value):
            values = {"field": field.verbose_name, "object": _describe(changes)}
            if recreating:
                message = _(
                    "%(object)s was recreated without its %(field)s: the file no longer exists."
                )
            else:
                message = _(
                    "The earlier %(field)s of %(object)s no longer exists, so the current one "
                    "was kept."
                )
            warnings.append(message % values)
            old_value = current
    setattr(obj, field.attname, old_value)


def _restorable(field):
    return not (field.primary_key or field.name in KEPT_FIELDS or getattr(field, "auto_now", False))


def _untracked_dependents(model):
    """The kinds of records a delete of a ``model`` object removes or unlinks that have no
    edit history, so a revert can't bring them back, e.g. an issue's collection items.
    """
    names = set()
    for rel in model._meta.related_objects:
        related = rel.related_model
        if hasattr(related._meta, "simple_history_manager_attribute") or hasattr(
            related, "instance_type"
        ):
            continue  # Tracked (or a history model itself).
        if rel.many_to_many:
            if not rel.through._meta.auto_created:
                continue  # Listed through its link model's foreign key instead.
        elif rel.on_delete is not CASCADE:
            continue  # Left alone, unlinked (``_unlinked_dependents``), or blocking.
        names.add(str(related._meta.verbose_name_plural).lower())
    return sorted(names)


def _unlinked_dependents(model):
    """The kinds of records a delete of a ``model`` object unlinks, tracked or not, e.g.
    an imprint's series: a SET_NULL (or SET_DEFAULT, SET) relation is applied with an
    update that writes no history, so a revert can't tell which to link again.
    """
    names = set()
    for rel in model._meta.related_objects:
        if rel.many_to_many or rel.on_delete in (CASCADE, DO_NOTHING, PROTECT, RESTRICT):
            continue
        names.add(str(rel.related_model._meta.verbose_name_plural).lower())
    return sorted(names)


def _dependent_warnings(recreated):
    """Warnings about what the recreated objects' deletes took that a revert can't bring
    back, once per model: a series delete's hundreds of recreated issues get one.

    Args:
        recreated: ``{model: [ObjectChanges]}`` of the recreated objects.
    """
    warnings = []
    for model, changes_list in recreated.items():
        count = len(changes_list)
        values = {
            "objects": _describe(changes_list[0])
            if count == 1
            else f"{count} {model._meta.verbose_name_plural}",
        }
        if kinds := _untracked_dependents(model):
            warnings.append(
                ngettext(
                    "%(objects)s was recreated, but any %(kinds)s deleted with it have no "
                    "edit history and couldn't be restored.",
                    "%(objects)s were recreated, but any %(kinds)s deleted with them have "
                    "no edit history and couldn't be restored.",
                    count,
                )
                % {**values, "kinds": ", ".join(kinds)}
            )
        if kinds := _unlinked_dependents(model):
            warnings.append(
                ngettext(
                    "%(objects)s was recreated, but any %(kinds)s that were linked to it "
                    "were unlinked without edit history, so they couldn't be linked again.",
                    "%(objects)s were recreated, but any %(kinds)s that were linked to them "
                    "were unlinked without edit history, so they couldn't be linked again.",
                    count,
                )
                % {**values, "kinds": ", ".join(kinds)}
            )
    return warnings


def _recreate(changes, reviewer, reason, warnings):
    """Recreate a deleted object from ``changes.base``, with its fields and links."""
    base = changes.base
    obj = base.instance
    for field in type(base).tracked_fields:
        if _restorable(field):
            _restore_field(obj, field, changes, True, warnings)
    if hasattr(obj, "edited_by_id"):
        obj.edited_by = reviewer
    _mark(obj, reviewer, reason)
    obj.save(force_insert=True)
    for m2m_field in base._history_m2m_fields:
        getattr(obj, m2m_field.name).set(diff.m2m_ids(base, m2m_field.name))


def _undo(changes, reviewer, reason, warnings):
    """Undo the changeset's net changes to an object that still exists."""
    obj = changes.model._base_manager.get(pk=changes.pk)
    _mark(obj, reviewer, reason)
    scalar_changed = False
    for change in changes.changes:
        field = changes.model._meta.get_field(change.field)
        if field.many_to_many:
            m2m = history_diff.get_field(changes.model, change.field, ManyToManyField)
            old = set(history_diff.extract_m2m_ids(m2m, change.old) or ())
            new = set(history_diff.extract_m2m_ids(m2m, change.new) or ())
            manager = getattr(obj, change.field)
            if added := new - old:
                manager.remove(*added)
            if removed := old - new:
                manager.add(*removed)
        elif _restorable(field):
            _restore_field(obj, field, changes, False, warnings)
            scalar_changed = True
    if scalar_changed:
        if hasattr(obj, "edited_by_id"):
            obj.edited_by = reviewer
        obj.save()


def revert(changeset, reviewer, objects=None):
    """Restore everything ``changeset`` changed. Writes nothing if any part fails: image
    files replaced or deleted along the way are only removed once the review commits.

    Doesn't change the changeset itself: the caller records the outcome.

    Returns:
        Warnings for the reviewer about anything that couldn't be put back exactly,
        e.g. an image whose earlier file has been deleted.

    Raises:
        RevertRefusedError: Another edit has since changed what the changeset changed,
            deleting an object it created would delete records it didn't make, an object
            has no earlier version to restore, or restoring one failed (e.g. its old slug
            has been taken).
    """
    if objects is None:
        objects = diff.object_changes(changeset)
    check_revertible(objects)
    reason = change_reason(changeset)
    root = diff.find_root(changeset, objects)
    to_delete = [c for c in objects if c.created and not c.net_unchanged]
    to_restore = [c for c in objects if not c.created and not c.net_unchanged]
    warnings = []
    try:
        with suppress_changesets(), transaction.atomic():
            # Children first, so the root's cascade doesn't delete them without a reason.
            for changes in sorted(to_delete, key=lambda c: c is root):
                _delete(changes, reviewer, reason)
            # In ``objects`` order: the root, then its children, then secondary objects,
            # so a recreated object's parent, and anything its links point at, is back.
            recreated = defaultdict(list)
            for changes in to_restore:
                if changes.deleted:
                    _recreate(changes, reviewer, reason, warnings)
                    recreated[changes.model].append(changes)
                else:
                    _undo(changes, reviewer, reason, warnings)
            warnings.extend(_dependent_warnings(recreated))
            # Foreign keys are checked at commit (they're deferred), long after this. Check
            # them now, so restoring a reference to an object deleted since (an old
            # series, a credit's creator, a re-added character) is refused here.
            transaction.get_connection().check_constraints()
    except ProtectedError as exc:
        raise RevertRefusedError(
            _("It can't be reverted, because other records now depend on what it created.")
        ) from exc
    except DatabaseError as exc:  # An IntegrityError: a slug taken, an object gone, ...
        if is_lock_conflict(exc):
            raise  # Not a clash with the data; the caller reports it.
        LOGGER.warning("Reverting changeset #%s failed: %s", changeset.pk, exc)
        raise RevertRefusedError(
            _("It can't be reverted, because the earlier values clash with current data.")
        ) from exc
    return warnings

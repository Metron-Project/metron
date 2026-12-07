import logging
from functools import partial

from django.core.exceptions import FieldDoesNotExist
from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone

from api.cache import ModelLabel, bump_model_version
from comicsdb.files import delete_unless_in_use, keep_replaced_files
from comicsdb.m2m_changes import changed_pks

LOGGER = logging.getLogger(__name__)


def pre_delete_image(sender, instance, origin=None, **kwargs):
    """Delete the image and its thumbnails once the delete commits, so a delete that is
    rolled back keeps them. Kept for now if ``keep_replaced_files`` says so, and kept if
    another object still uses the file."""
    if instance.image and not keep_replaced_files(instance, origin=origin):
        transaction.on_commit(partial(delete_unless_in_use, sender, instance.image), robust=True)


def pre_delete_credit(sender, instance, **kwargs):
    LOGGER.info("Deleting %s credit for %s", instance.creator, instance.issue)


def update_series_modified_on_issue_change(sender, instance, **kwargs):
    """post_save/post_delete receiver for Issue: touch its Series and bump both caches."""
    from comicsdb.models import Series  # noqa: PLC0415

    Series.objects.filter(pk=instance.series_id).update(modified=timezone.now())
    bump_model_version(ModelLabel.ISSUE)
    bump_model_version(ModelLabel.SERIES)


def update_related_modified(parent_model, instance, pks):
    """Shared logic for Issue.arcs/characters/teams changes.

    Bumps both sides of the relationship's `modified`: the parent (Arc/
    Character/Team -- for its own issue_list cache) and the specific
    Issue(s) involved (for that issue's own cached detail response, which
    embeds this relationship). ``pks`` holds the pks on the other side of
    ``instance`` that were actually added or removed (see changed_pks), so
    both updates are scoped to the objects affected -- never a blanket
    update -- so this doesn't reintroduce the cross-contamination that
    ModelLabel.ISSUE/SERIES had as global version counters.
    """
    from comicsdb.models import Issue  # noqa: PLC0415

    now = timezone.now()
    if isinstance(instance, Issue):
        # issue.arcs.add(...)/.remove()/.clear() -- instance is the Issue.
        Issue.objects.filter(pk=instance.pk).update(modified=now)
        parent_model.objects.filter(pk__in=pks).update(modified=now)
    else:
        # instance is the parent (e.g. arc.issues.add/clear(...))
        parent_model.objects.filter(pk=instance.pk).update(modified=now)
        Issue.objects.filter(pk__in=pks).update(modified=now)


def update_related_modified_on_m2m_change(parent_model, cache_label, **kwargs):
    """m2m_changed receiver for Issue.arcs/characters/teams.

    Connected in comicsdb/apps.py as ``partial(receiver, parent_model, cache_label)``.
    When objects were actually added or removed, bumps ``modified`` on both
    sides (see update_related_modified) and the parent's cache version.
    """
    pks = changed_pks("related_modified", **kwargs)
    if pks:
        update_related_modified(parent_model, kwargs["instance"], pks)
        bump_model_version(cache_label)


def update_issue_modified_on_universe_change(sender, instance, **kwargs):
    """Issue.universes is a M2M, but -- unlike arcs/characters/teams --
    Universe has no issue_list-style action needing its own side bumped,
    so only the Issue side needs updating here for the issue's cached
    detail response (which embeds `universes`) to invalidate. The ISSUE
    cache version is also bumped since IssueListSerializer embeds
    `modified`, and that field just changed for this issue. Nothing is
    bumped when no universe was actually added or removed."""
    pks = changed_pks("universe_modified", sender=sender, instance=instance, **kwargs)
    if not pks:
        return

    from comicsdb.models import Issue  # noqa: PLC0415

    issue_pks = {instance.pk} if isinstance(instance, Issue) else pks
    Issue.objects.filter(pk__in=issue_pks).update(modified=timezone.now())
    bump_model_version(ModelLabel.ISSUE)


def update_issue_modified_on_reprint_change(sender, instance, **kwargs):
    """Issue.reprints is a symmetric self-referential M2M -- both sides of
    a reprints.add()/.remove() are Issue instances, so bump both the issue
    the change was made through and the issue(s) actually linked or
    unlinked on the other side; both cached detail responses embed
    `reprints`. The ISSUE cache version is also bumped since
    IssueListSerializer embeds `modified`."""
    pks = changed_pks("reprint_modified", sender=sender, instance=instance, **kwargs)
    if not pks:
        return

    from comicsdb.models import Issue  # noqa: PLC0415

    Issue.objects.filter(pk__in=pks | {instance.pk}).update(modified=timezone.now())
    bump_model_version(ModelLabel.ISSUE)


def update_issue_modified_on_variant_change(sender, instance, **kwargs):
    """Variant changes aren't reflected on the parent Issue's `modified` by
    default; bump it explicitly so the issue's cached detail response
    (which embeds variants) invalidates. The ISSUE cache version is also
    bumped since IssueListSerializer embeds `modified`."""
    from comicsdb.models import Issue  # noqa: PLC0415

    Issue.objects.filter(pk=instance.issue_id).update(modified=timezone.now())
    bump_model_version(ModelLabel.ISSUE)


def update_issue_modified_on_credit_change(sender, instance, **kwargs):
    """Credits changes aren't reflected on the parent Issue's `modified` by
    default; bump it explicitly so the issue's cached detail response
    (which embeds credits) invalidates."""
    from comicsdb.models import Issue  # noqa: PLC0415

    Issue.objects.filter(pk=instance.issue_id).update(modified=timezone.now())
    bump_model_version(ModelLabel.ISSUE)


def update_issue_modified_on_credit_role_change(sender, instance, **kwargs):
    """Credits.role is a M2M -- .add()/.remove()/.set() don't call
    Credits.save(), so update_issue_modified_on_credit_change (a post_save
    hook) never fires for role-only changes. In particular,
    CreditSerializer.create() calls Credits.objects.create() (bumping
    Issue.modified with an empty role list) and only then calls
    credit.role.add(...): without this second bump, a request landing in
    that window could cache the issue with an empty role list under a
    `modified` key that's never touched again. Nothing is bumped when no
    role was actually added or removed."""
    pks = changed_pks("credit_role_modified", sender=sender, instance=instance, **kwargs)
    if not pks:
        return

    from comicsdb.models import Credits, Issue  # noqa: PLC0415

    if isinstance(instance, Credits):
        # credit.role.add(...) -- instance is the credit.
        issues = Issue.objects.filter(pk=instance.issue_id)
    else:
        # role.credits_set.add(...) -- instance is the Role; pks are the credits.
        issues = Issue.objects.filter(pk__in=Credits.objects.filter(pk__in=pks).values("issue_id"))
    issues.update(modified=timezone.now())
    bump_model_version(ModelLabel.ISSUE)


def bump_owner_modified_on_m2m_change(owner_model, cache_label, **kwargs):
    """Shared logic for m2m_changed signals on a plain (non-Issue) m2m field
    where only the owning side's own cached response embeds the relation --
    Character.creators/teams/universes, Team.creators/universes,
    Series.genres. When objects were actually added or removed, bumps the
    owner's `modified` (self-invalidates its detail cache, which embeds the
    relation) and its cache version (its list response also embeds
    `modified`, which just changed).

    Connected in comicsdb/apps.py as ``partial(receiver, owner_model, cache_label)``.
    """
    pks = changed_pks(f"owner_modified_{owner_model._meta.label}", **kwargs)
    if not pks:
        return

    instance = kwargs["instance"]
    # e.g. character.creators.add(...) -- instance is the owner. Otherwise
    # (creator.characters.add(...)) instance is the related object, and pks
    # holds the affected owners.
    owner_pks = {instance.pk} if isinstance(instance, owner_model) else pks
    owner_model.objects.filter(pk__in=owner_pks).update(modified=timezone.now())
    bump_model_version(cache_label)


def update_series_modified_on_associated_change(sender, instance, **kwargs):
    """Series.associated is a self-referential m2m -- both sides of an
    associated.add()/.remove() are Series instances (like Issue.reprints),
    so bump both the series the change was made through and the series
    actually linked or unlinked on the other side; both cached detail
    responses embed `associated`."""
    pks = changed_pks("associated_modified", sender=sender, instance=instance, **kwargs)
    if not pks:
        return

    from comicsdb.models import Series  # noqa: PLC0415

    Series.objects.filter(pk__in=pks | {instance.pk}).update(modified=timezone.now())
    bump_model_version(ModelLabel.SERIES)


def bump_cache(label, sender, instance, **kwargs):
    """Generic post_save/post_delete receiver for the models whose cache
    invalidation is *only* "bump my own version counter" -- Arc, Character,
    Creator, Imprint, Publisher, Series, Team, Universe. Wired up via
    functools.partial(bump_cache, label) in comicsdb/apps.py so one
    function covers all eight instead of eight near-identical wrappers."""
    bump_model_version(label)


def track_name_change(sender, instance, update_fields=None, **kwargs):
    """pre_save receiver recording whether this save changes `name`, for
    bump_cache_on_name_change() to read in post_save. A new row can't be
    embedded in any cached response yet, so creation never counts as a
    change."""
    if instance._state.adding or (update_fields is not None and "name" not in update_fields):
        instance._cache_name_changed = False
        return
    old_name = sender.objects.filter(pk=instance.pk).values_list("name", flat=True).first()
    instance._cache_name_changed = old_name != instance.name


def bump_cache_on_name_change(label, sender, instance, **kwargs):
    """post_save receiver bumping a *_NAME counter (see ModelLabel) only when
    track_name_change() saw `name` change. Defaults to bumping if the
    pre_save flag is missing, so an unexpected path errs toward freshness."""
    if instance.__dict__.pop("_cache_name_changed", True):
        bump_model_version(label)


def _touch_attribution_parent(content_type_id, object_id):
    """Attribution is a generic relation, so saving or deleting one doesn't
    touch its parent row. Bump the parent's `modified` explicitly so its
    cached detail response (which embeds `attribution`) self-invalidates,
    and its cache version, since its list response embeds `modified`."""
    from django.contrib.contenttypes.models import ContentType  # noqa: PLC0415

    # get_for_id() is served from ContentType's in-process cache.
    model = ContentType.objects.get_for_id(content_type_id).model_class()
    if model is None:
        return
    # The generic FK accepts any model; only bump ones that track `modified`.
    try:
        model._meta.get_field("modified")
    except FieldDoesNotExist:
        return
    model.objects.filter(pk=object_id).update(modified=timezone.now())
    try:
        label = ModelLabel(model._meta.model_name)
    except ValueError:
        return
    bump_model_version(label)


def update_parent_modified_on_attribution_save(sender, instance, raw=False, **kwargs):
    # Fixture loading may run before the ContentType/parent rows exist.
    if raw:
        return
    # Only the current parent is bumped: nothing reassigns an attribution to a
    # different parent, so code that does must bump the old parent itself.
    _touch_attribution_parent(instance.content_type_id, instance.object_id)


def update_parent_modified_on_attribution_delete(sender, instance, origin=None, **kwargs):
    # Attributions are only deleted on their own (instance or queryset
    # delete) or by cascade when their parent is deleted. In the cascade
    # case the parent is going away too, so there's nothing to bump.
    parent = (instance.content_type_id, instance.object_id)
    if isinstance(origin, sender):
        _touch_attribution_parent(*parent)
    elif isinstance(origin, QuerySet) and origin.model is sender:
        # A queryset delete sends post_delete per row; bump each parent once.
        touched = origin.__dict__.setdefault("_touched_attribution_parents", set())
        if parent not in touched:
            touched.add(parent)
            _touch_attribution_parent(*parent)

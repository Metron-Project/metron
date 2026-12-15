"""Points and accuracy: what an approved review earns, and what a reverted one costs.

Every change to a profile's points or accuracy is written to the ``ScoreEvent`` ledger.
"""

from django.db import transaction
from django.db.models import Q, Sum

from moderation import conf, diff, notifications
from moderation.models import ContributorProfile, ScoreEvent, Tier
from moderation.services import compute_tier, get_profile, recalculate_tier


def score_changes(changeset, objects=None):
    """Return the points ``changeset``'s net changes earn when approved.

    ``POINTS_PER_FIELD`` for each field of the root object that changed (each field set,
    for an object the changeset created), and ``POINTS_PER_RELATED_RECORD`` for each
    child record (credit, variant, attribution) added, changed or removed. Objects
    created and deleted again, or saved without any change, earn nothing, and nor do
    secondary objects (the other side of a link, or a cascaded deletion).

    Deleting the root object counts as one change, whatever its delete cascaded to (its
    credits, variants, ...), and whatever the changeset did to it before.
    """
    if objects is None:
        objects = diff.object_changes(changeset)
    root = diff.find_root(changeset, objects)
    if root is not None and root.deleted and not root.net_unchanged:
        return conf.get("POINTS_PER_FIELD")
    points = 0
    for changes in objects:
        if changes.net_unchanged or changes.secondary:
            continue
        # A deletion counts as one change.
        changed = 1 if changes.deleted else len(_scored(changes.changes))
        if changes is root:
            points += conf.get("POINTS_PER_FIELD") * changed
        elif changed:
            points += conf.get("POINTS_PER_RELATED_RECORD")
    return points


def _scored(changes):
    """The changes that earn points: not the slug, which is generated from the name, nor
    a money field's currency, which counts with its amount.
    """
    return [c for c in changes if c.field != "slug" and not c.field.endswith("_currency")]


def _recalculate_tier(profile, acted_at):
    """``recalculate_tier``, telling the contributor if the tier they act at changed.

    ``acted_at`` is the tier their points and accuracy gave before this change, as
    ``effective_tier`` computes it: not the stored ``tier``, which can lag behind it
    (e.g. after ``MODERATION["TIERS"]`` changes), so nobody is told of a change that
    didn't happen to them.

    Returns:
        The profile's stored ``(old_tier, new_tier)``.
    """
    tiers = recalculate_tier(profile)
    now_at = compute_tier(profile.points, profile.accuracy)
    if now_at != acted_at and not profile.user.is_superuser:
        kind = notifications.Kind.PROMOTED if now_at > acted_at else notifications.Kind.DEMOTED
        notifications.notify(profile.user, kind, tier=now_at)
    return tiers


def _locked_profile(user):
    profile = get_profile(user)
    return ContributorProfile.objects.select_for_update().get(pk=profile.pk)


def lock_profiles(*users):
    """Lock the profiles of ``users`` (``None`` is skipped), by pk: a transaction that
    changes more than one profile takes them in this order first, so two such
    transactions can't deadlock taking them in opposite orders.
    """
    pks = [get_profile(user).pk for user in users if user is not None]
    list(ContributorProfile.objects.select_for_update().filter(pk__in=pks).order_by("pk"))


def award_points(user, points, changeset=None):
    """Give ``user`` ``points`` for an approved review, with the accuracy bonus they earn.

    Accuracy gains 1 for every ``ACCURACY_BONUS_EVERY`` points crossed, up to
    ``ACCURACY_MAX``.

    Returns:
        The profile's ``(old_tier, new_tier)``.
    """
    if points <= 0:
        # Nothing to record: approving a change that adds up to nothing earns nothing.
        profile = get_profile(user)
        return Tier(profile.tier), Tier(profile.tier)
    with transaction.atomic():
        profile = _locked_profile(user)
        acted_at = compute_tier(profile.points, profile.accuracy)
        old_points = profile.points
        profile.points += points
        every = conf.get("ACCURACY_BONUS_EVERY")
        earned = profile.points // every - old_points // every
        bonus = max(0, min(earned, conf.get("ACCURACY_MAX") - profile.accuracy))
        profile.accuracy += bonus
        profile.save(update_fields=["points", "accuracy", "modified"])
        ScoreEvent.objects.create(
            user=user,
            changeset=changeset,
            reason=ScoreEvent.Reason.APPROVED,
            points_delta=points,
        )
        if bonus:
            ScoreEvent.objects.create(
                user=user,
                changeset=changeset,
                reason=ScoreEvent.Reason.ACCURACY_BONUS,
                accuracy_delta=bonus,
            )
        return _recalculate_tier(profile, acted_at)


def penalize(user, reason, amount, changeset=None):
    """Take ``amount`` accuracy from ``user`` for ``reason`` (a ``ScoreEvent.Reason``).

    Returns:
        The profile's ``(old_tier, new_tier)``.
    """
    with transaction.atomic():
        profile = _locked_profile(user)
        acted_at = compute_tier(profile.points, profile.accuracy)
        profile.accuracy -= amount
        profile.save(update_fields=["accuracy", "modified"])
        ScoreEvent.objects.create(
            user=user, changeset=changeset, reason=reason, accuracy_delta=-amount
        )
        return _recalculate_tier(profile, acted_at)


def reverse_penalties(user, changeset, reasons):
    """Give back the accuracy ``user`` lost for ``changeset`` for any of ``reasons``,
    e.g. a rejection a reviewer's flagged decision cost them, up to ``ACCURACY_MAX``.

    Penalties reversed before aren't reversed again, and a decision that cost nothing
    (a stale held change's rejection) has nothing to reverse.

    Returns:
        The profile's ``(old_tier, new_tier)``, or ``None`` if nothing was given back.
    """
    with transaction.atomic():
        profile = _locked_profile(user)
        acted_at = compute_tier(profile.points, profile.accuracy)
        totals = ScoreEvent.objects.filter(user=user, changeset=changeset).aggregate(
            lost=Sum("accuracy_delta", filter=Q(reason__in=reasons), default=0),
            given_back=Sum(
                "accuracy_delta",
                filter=Q(reason=ScoreEvent.Reason.PENALTY_REVERSED),
                default=0,
            ),
        )
        lost = -totals["lost"]
        amount = min(lost - totals["given_back"], conf.get("ACCURACY_MAX") - profile.accuracy)
        if amount <= 0:
            return None
        profile.accuracy += amount
        profile.save(update_fields=["accuracy", "modified"])
        ScoreEvent.objects.create(
            user=user,
            changeset=changeset,
            reason=ScoreEvent.Reason.PENALTY_REVERSED,
            accuracy_delta=amount,
        )
        return _recalculate_tier(profile, acted_at)

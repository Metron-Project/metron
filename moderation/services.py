"""Rules of the review system: tiers, how an edit is handled, and who may review it."""

from enum import StrEnum

from django.apps import apps
from django.contrib.contenttypes.models import ContentType

from moderation import conf
from moderation.models import ChangeSet, ContributorProfile, Tier


class EditMode(StrEnum):
    """How a contributor's edit to a model is handled."""

    #: Not saved until a reviewer approves it.
    HELD = "held"
    #: Saved now, and queued for review afterwards.
    LIVE_REVIEWED = "live_reviewed"
    #: Saved now, and not queued.
    LIVE_TRUSTED = "live_trusted"


def model_key(model):
    """Return ``"app_label.model_name"`` for a model class or instance."""
    return model._meta.label_lower


def is_high_impact(model):
    """Whether changes to ``model`` are always held and need the top tier to review."""
    # Compared in lowercase, as model_key() is: labels are case-insensitive elsewhere in
    # Django (e.g. apps.get_model), so "comicsdb.Series" must match too.
    return model_key(model) in {label.lower() for label in conf.get("HIGH_IMPACT_MODELS")}


def compute_tier(points, accuracy):
    """Return the highest tier whose points and accuracy minimums are both met."""
    tier = Tier.T0
    for candidate, min_points, min_accuracy in conf.get("TIERS"):
        if points >= min_points and accuracy >= min_accuracy:
            tier = max(tier, Tier(candidate))
    return tier


def get_profile(user):
    """Return ``user``'s contributor profile, creating it on first use."""
    profile, _created = ContributorProfile.objects.get_or_create(user=user)
    return profile


def recalculate_tier(profile):
    """Update ``profile.tier`` from its points and accuracy.

    Returns:
        ``(old_tier, new_tier)``, so callers can tell contributors about a promotion
        or demotion.
    """
    old_tier = Tier(profile.tier)
    new_tier = compute_tier(profile.points, profile.accuracy)
    if new_tier != old_tier:
        profile.tier = new_tier
        profile.save(update_fields=["tier", "modified"])
    return old_tier, new_tier


def is_exempt(user):
    """Whether ``user``'s edits skip moderation entirely: site admins' always do."""
    return user.is_superuser


def effective_tier(user):
    """Return the tier ``user`` acts at; superusers act at the top tier.

    Computed from the profile's points and accuracy rather than read from its stored
    ``tier``, so changes to ``MODERATION["TIERS"]`` apply at once.
    """
    if not user.is_authenticated:
        return Tier.T0
    if user.is_superuser:
        return Tier.T3
    # A read, so look the profile up without creating one: permission checks run on
    # every page that lists changesets.
    scores = ContributorProfile.objects.filter(user=user).values_list("points", "accuracy").first()
    return tier_from_scores(user, *(scores or (None, None)))


def tier_from_scores(user, points, accuracy):
    """``user``'s ``effective_tier``, given their profile's ``points`` and ``accuracy``
    (``None`` if they have no profile), e.g. fetched with many users in one query.
    """
    if user.is_superuser:
        return Tier.T3
    if points is None:  # No profile scores like a new one.
        return compute_tier(0, conf.get("ACCURACY_START"))
    return compute_tier(points, accuracy)


def edit_mode(user, model):
    """Return how ``user``'s create or edit of a ``model`` object is handled."""
    if not conf.enabled() or is_exempt(user):
        return EditMode.LIVE_TRUSTED
    if is_high_impact(model):
        return EditMode.HELD
    tier = effective_tier(user)
    if tier == Tier.T0:
        return EditMode.HELD
    if tier == Tier.T1:
        return EditMode.LIVE_REVIEWED
    return EditMode.LIVE_TRUSTED


def can_review_model(user, model, tier=None):
    """Whether ``user`` may review changes to ``model`` objects at all.

    ``tier`` is ``user``'s ``effective_tier``, if the caller has it already.
    """
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if tier is None:
        tier = effective_tier(user)
    if is_high_impact(model):
        return tier >= Tier.T3
    return tier >= Tier.T2


def can_review(user, changeset):
    """Whether ``user`` may approve, reject or revert ``changeset``.

    Nobody reviews their own changes, except superusers, who may always review their own.
    """
    if changeset.status != ChangeSet.Status.PENDING:
        return False
    if user.pk == changeset.contributor_id and not user.is_superuser:
        return False
    model = changeset.content_type.model_class()
    if model is None:
        # A stale content type: its model was removed or renamed.
        return False
    return can_review_model(user, model)


#: Models whose objects are reviewed (``app_label.model_name``). Matches the models
#: ``moderation.handlers`` can replay.
ROOT_MODELS = frozenset(
    f"comicsdb.{name}"
    for name in (
        "arc",
        "character",
        "creator",
        "imprint",
        "issue",
        "publisher",
        "series",
        "team",
        "universe",
    )
)


def is_reviewer(user, tier=None):
    """Whether ``user`` may review changes to any model, i.e. sees the review queue.

    ``tier`` is ``user``'s ``effective_tier``, if the caller has it already.
    """
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return (effective_tier(user) if tier is None else tier) >= Tier.T2


def _content_types(labels):
    models = []
    for label in labels:
        try:
            models.append(apps.get_model(label))
        except LookupError, ValueError:
            continue
    return list(ContentType.objects.get_for_models(*models).values())


def root_content_types():
    """The content types of the reviewed models (``ROOT_MODELS``) that still exist."""
    return _content_types(ROOT_MODELS)


def reviewable_changesets(user, tier=None):
    """The pending changesets ``user`` may review (see ``can_review``), held and live.

    Changesets of the reviewed models only: one whose model no longer exists can't be
    reviewed. ``tier`` is ``user``'s ``effective_tier``, if the caller has it already.
    """
    pending = ChangeSet.objects.filter(
        status=ChangeSet.Status.PENDING,
        content_type__in=root_content_types(),
    )
    if not user.is_authenticated:
        return pending.none()
    if user.is_superuser:
        return pending
    if tier is None:
        tier = effective_tier(user)
    if tier < Tier.T2:
        return pending.none()
    pending = pending.exclude(contributor=user)
    if tier < Tier.T3:
        pending = pending.exclude(content_type__in=_content_types(conf.get("HIGH_IMPACT_MODELS")))
    return pending


def tier_progress(points, accuracy, tier):
    """How far a contributor at ``tier``, with ``points`` and ``accuracy``, is from the
    next tier, and how close to losing their own.

    Returns:
        A dict with ``minimum`` (the current tier's ``(points, accuracy)``, ``None`` for
        T0) and ``next``: ``None`` at the top tier, else a dict of the next ``tier``, its
        ``points`` and ``accuracy`` minimums, the ``points_needed`` and
        ``accuracy_needed`` to reach them, and ``percent``, the share of its points
        earned (0-100).
    """
    tiers = sorted(
        (Tier(t), min_points, min_accuracy) for t, min_points, min_accuracy in conf.get("TIERS")
    )
    minimum = next(((p, a) for t, p, a in tiers if t == tier), None)
    above = [entry for entry in tiers if entry[0] > tier]
    progress = {"minimum": minimum, "next": None}
    if above:
        next_tier, min_points, min_accuracy = above[0]
        progress["next"] = {
            "tier": next_tier,
            "points": min_points,
            "accuracy": min_accuracy,
            "points_needed": max(0, min_points - points),
            "accuracy_needed": max(0, min_accuracy - accuracy),
            "percent": 100 if min_points <= 0 else min(100, int(points * 100 / min_points)),
        }
    return progress

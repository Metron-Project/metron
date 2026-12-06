import pytest
from django.contrib.contenttypes.models import ContentType
from django.db import IntegrityError

from comicsdb.models import Character, Imprint, Issue, Publisher, Series
from moderation import conf
from moderation.models import ChangeSet, ContributorProfile, Tier
from moderation.services import (
    EditMode,
    can_review,
    can_review_model,
    compute_tier,
    edit_mode,
    effective_tier,
    get_profile,
    is_high_impact,
    recalculate_tier,
)


@pytest.fixture
def moderation_on(settings):
    settings.MODERATION_ENABLED = True
    settings.MODERATION_EXEMPT_SUPERUSERS = True
    return settings


@pytest.fixture
def user_at(create_user):
    """Create a user whose points and accuracy are the given tier's minimums."""

    def make(tier, **kwargs):
        user = create_user(**kwargs)
        profile = get_profile(user)
        minimums = {t: (points, accuracy) for t, points, accuracy in conf.get("TIERS")}
        profile.points, profile.accuracy = minimums.get(tier, (0, 100))
        recalculate_tier(profile)
        profile.save()
        assert profile.tier == tier
        return user

    return make


def _changeset(user, model, **kwargs):
    return ChangeSet.objects.create(
        contributor=user,
        content_type=ContentType.objects.get_for_model(model),
        mode=kwargs.pop("mode", ChangeSet.Mode.LIVE),
        high_impact=is_high_impact(model),
        **kwargs,
    )


@pytest.mark.parametrize(
    ("points", "accuracy", "expected"),
    [
        (0, 100, Tier.T0),
        (999, 100, Tier.T0),
        (1_000, 90, Tier.T1),
        (1_000, 89, Tier.T0),
        (9_999, 100, Tier.T1),
        (10_000, 95, Tier.T2),
        (10_000, 94, Tier.T1),
        (50_000, 95, Tier.T3),
        # Plenty of points, but accuracy too low for the reviewer tiers.
        (60_000, 94, Tier.T1),
        (60_000, 89, Tier.T0),
    ],
)
def test_compute_tier(points, accuracy, expected):
    assert compute_tier(points, accuracy) == expected


def test_compute_tier_any_order(settings):
    settings.MODERATION = {"TIERS": ((3, 50_000, 95), (2, 10_000, 95), (1, 1_000, 90))}
    assert compute_tier(60_000, 99) == Tier.T3
    assert compute_tier(5_000, 99) == Tier.T1


def test_compute_tier_uses_settings(settings):
    settings.MODERATION = {"TIERS": ((1, 10, 50),)}
    assert compute_tier(10, 50) == Tier.T1
    assert compute_tier(100_000, 100) == Tier.T1


def test_get_profile_creates_once(create_user):
    user = create_user()
    profile = get_profile(user)
    assert (profile.points, profile.accuracy, profile.tier) == (0, 100, Tier.T0)
    assert get_profile(user) == profile
    assert ContributorProfile.objects.filter(user=user).count() == 1


def test_recalculate_tier_promotes_and_demotes(create_user):
    profile = get_profile(create_user())
    profile.points = 12_000
    profile.save()
    assert recalculate_tier(profile) == (Tier.T0, Tier.T2)
    profile.refresh_from_db()
    assert profile.tier == Tier.T2

    profile.accuracy = 92
    profile.save()
    assert recalculate_tier(profile) == (Tier.T2, Tier.T1)
    profile.refresh_from_db()
    assert profile.tier == Tier.T1


def test_is_high_impact():
    assert is_high_impact(Publisher)
    assert is_high_impact(Series)
    assert is_high_impact(Imprint)
    assert not is_high_impact(Issue)
    assert not is_high_impact(Character)


def test_is_high_impact_ignores_label_case(settings):
    settings.MODERATION = {"HIGH_IMPACT_MODELS": ("comicsdb.Issue",)}
    assert is_high_impact(Issue)
    assert not is_high_impact(Series)


def test_edit_mode_disabled_is_always_live(settings, user_at):
    settings.MODERATION_ENABLED = False
    user = user_at(Tier.T0)
    assert edit_mode(user, Issue) == EditMode.LIVE_TRUSTED
    assert edit_mode(user, Publisher) == EditMode.LIVE_TRUSTED


@pytest.mark.parametrize(
    ("tier", "expected"),
    [
        (Tier.T0, EditMode.HELD),
        (Tier.T1, EditMode.LIVE_REVIEWED),
        (Tier.T2, EditMode.LIVE_TRUSTED),
        (Tier.T3, EditMode.LIVE_TRUSTED),
    ],
)
def test_edit_mode_by_tier(moderation_on, user_at, tier, expected):
    assert edit_mode(user_at(tier), Issue) == expected


@pytest.mark.parametrize("model", [Publisher, Series, Imprint])
def test_edit_mode_high_impact_always_held(moderation_on, user_at, model):
    assert edit_mode(user_at(Tier.T3), model) == EditMode.HELD


def test_edit_mode_superuser_exempt(moderation_on, create_user):
    admin = create_user(is_superuser=True)
    assert edit_mode(admin, Publisher) == EditMode.LIVE_TRUSTED


def test_edit_mode_superuser_not_exempt(moderation_on, create_user):
    moderation_on.MODERATION_EXEMPT_SUPERUSERS = False
    admin = create_user(is_superuser=True)
    assert edit_mode(admin, Publisher) == EditMode.HELD
    assert edit_mode(admin, Issue) == EditMode.LIVE_TRUSTED


@pytest.mark.parametrize(
    ("tier", "low_impact", "high_impact"),
    [
        (Tier.T0, False, False),
        (Tier.T1, False, False),
        (Tier.T2, True, False),
        (Tier.T3, True, True),
    ],
)
def test_can_review_model(user_at, tier, low_impact, high_impact):
    user = user_at(tier)
    assert can_review_model(user, Issue) is low_impact
    assert can_review_model(user, Series) is high_impact


def test_can_review_model_superuser(create_user):
    assert can_review_model(create_user(is_superuser=True), Series)


def test_can_review_not_own_changeset(user_at):
    reviewer = user_at(Tier.T3)
    assert not can_review(reviewer, _changeset(reviewer, Issue))
    assert can_review(reviewer, _changeset(user_at(Tier.T1), Issue))


def test_can_review_superuser_own_changeset(create_user):
    admin = create_user(is_superuser=True)
    assert can_review(admin, _changeset(admin, Series, mode=ChangeSet.Mode.HELD))


def test_can_review_stale_content_type(user_at):
    stale = ContentType.objects.create(app_label="comicsdb", model="removedmodel")
    changeset = ChangeSet.objects.create(
        contributor=user_at(Tier.T1), content_type=stale, mode=ChangeSet.Mode.LIVE
    )
    assert not can_review(user_at(Tier.T3), changeset)


def test_can_review_only_pending(user_at):
    reviewer = user_at(Tier.T3)
    changeset = _changeset(user_at(Tier.T1), Issue, status=ChangeSet.Status.APPROVED)
    assert not can_review(reviewer, changeset)


def test_can_review_high_impact_needs_t3(user_at):
    contributor = user_at(Tier.T0)
    changeset = _changeset(contributor, Series, mode=ChangeSet.Mode.HELD)
    assert changeset.high_impact
    assert not can_review(user_at(Tier.T2), changeset)
    assert can_review(user_at(Tier.T3), changeset)


def test_one_pending_held_change_per_object(user_at, publisher):
    kwargs = {"mode": ChangeSet.Mode.HELD, "object_id": publisher.pk}
    _changeset(user_at(Tier.T0), Publisher, **kwargs)
    with pytest.raises(IntegrityError):
        _changeset(user_at(Tier.T0), Publisher, **kwargs)


def test_held_creates_are_not_limited(user_at):
    # Held creates have no object yet, so any number can be pending.
    _changeset(user_at(Tier.T0), Publisher, mode=ChangeSet.Mode.HELD)
    _changeset(user_at(Tier.T0), Publisher, mode=ChangeSet.Mode.HELD)
    assert ChangeSet.objects.count() == 2


def test_effective_tier_follows_tier_settings(settings, user_at):
    # The stored tier isn't trusted: raising a threshold demotes at once.
    user = user_at(Tier.T2)
    assert get_profile(user).tier == Tier.T2
    settings.MODERATION = {"TIERS": ((1, 1_000, 90), (2, 20_000, 95), (3, 50_000, 95))}
    assert effective_tier(user) == Tier.T1
    assert not can_review_model(user, Issue)


def test_effective_tier_does_not_create_a_profile(create_user):
    user = create_user()
    assert effective_tier(user) == Tier.T0
    assert not ContributorProfile.objects.filter(user=user).exists()

"""Points, the accuracy bonus, penalties and tier changes (#712)."""

import pytest

from moderation import conf
from moderation.models import ScoreEvent, Tier
from moderation.scoring import award_points, penalize, reverse_penalties
from moderation.services import get_profile, tier_progress


def _set(user, points, accuracy):
    profile = get_profile(user)
    profile.points, profile.accuracy = points, accuracy
    profile.save()
    return profile


def test_accuracy_bonus_for_every_hundred_points(create_user):
    user = create_user()
    _set(user, 50, 90)

    award_points(user, 260)

    profile = get_profile(user)
    # 50 -> 310 crosses 100, 200 and 300.
    assert (profile.points, profile.accuracy) == (310, 93)
    bonus = ScoreEvent.objects.get(user=user, reason=ScoreEvent.Reason.ACCURACY_BONUS)
    assert bonus.accuracy_delta == 3
    approved = ScoreEvent.objects.get(user=user, reason=ScoreEvent.Reason.APPROVED)
    assert approved.points_delta == 260


def test_accuracy_bonus_is_capped(create_user):
    user = create_user()
    _set(user, 0, conf.get("ACCURACY_MAX") - 1)

    award_points(user, 500)

    assert get_profile(user).accuracy == conf.get("ACCURACY_MAX")
    bonus = ScoreEvent.objects.get(user=user, reason=ScoreEvent.Reason.ACCURACY_BONUS)
    assert bonus.accuracy_delta == 1


def test_no_accuracy_bonus_at_the_cap(create_user):
    user = create_user()

    award_points(user, 100)

    assert get_profile(user).accuracy == conf.get("ACCURACY_MAX")
    assert not ScoreEvent.objects.filter(reason=ScoreEvent.Reason.ACCURACY_BONUS).exists()


def test_no_accuracy_bonus_short_of_a_hundred(create_user):
    user = create_user()
    _set(user, 0, 95)

    award_points(user, 99)

    assert get_profile(user).accuracy == 95


def test_penalty_demotes_below_the_tier_minimum(user_at):
    user = user_at(Tier.T1)

    tiers = penalize(user, ScoreEvent.Reason.FLAGGED_CHANGE, 2)

    assert tiers == (Tier.T1, Tier.T0)
    profile = get_profile(user)
    assert profile.tier == Tier.T0
    # Points are never taken away.
    assert profile.points == 1_000
    event = ScoreEvent.objects.get(user=user)
    assert event.accuracy_delta == -2


def test_reverse_penalties_gives_back_once(create_user):
    user = create_user()
    penalize(user, ScoreEvent.Reason.REJECTED, 1)
    penalize(user, ScoreEvent.Reason.FLAGGED_CHANGE, 2)

    reverse_penalties(user, None, (ScoreEvent.Reason.REJECTED,))
    again = reverse_penalties(user, None, (ScoreEvent.Reason.REJECTED,))

    assert again is None
    assert get_profile(user).accuracy == conf.get("ACCURACY_START") - 2
    reversed_event = ScoreEvent.objects.get(reason=ScoreEvent.Reason.PENALTY_REVERSED)
    assert reversed_event.accuracy_delta == 1


def test_reverse_penalties_is_capped(create_user):
    user = create_user()
    penalize(user, ScoreEvent.Reason.REJECTED, 1)
    # Earned back since.
    award_points(user, 100)

    assert reverse_penalties(user, None, (ScoreEvent.Reason.REJECTED,)) is None
    assert get_profile(user).accuracy == conf.get("ACCURACY_MAX")


@pytest.mark.parametrize(
    ("points", "accuracy", "tier", "expected_next"),
    [
        (250, 100, Tier.T0, {"tier": Tier.T1, "points_needed": 750, "percent": 25}),
        (2_000, 92, Tier.T1, {"tier": Tier.T2, "points_needed": 8_000, "accuracy_needed": 3}),
        (60_000, 100, Tier.T3, None),
    ],
)
def test_tier_progress(points, accuracy, tier, expected_next):
    progress = tier_progress(points, accuracy, tier)

    if expected_next is None:
        assert progress["next"] is None
    else:
        assert expected_next.items() <= progress["next"].items()


def test_tier_progress_gives_the_current_tiers_minimum():
    assert tier_progress(2_000, 92, Tier.T1)["minimum"] == (1_000, 90)
    assert tier_progress(0, 100, Tier.T0)["minimum"] is None

from django.contrib.admin.sites import site
from django.test import RequestFactory

from moderation.models import ChangeSet, ContributorProfile, Flag, ScoreEvent, Tier
from moderation.services import get_profile


def test_profile_scores_are_read_only():
    # Points and accuracy change only through score events; the tier is computed.
    readonly = site._registry[ContributorProfile].readonly_fields
    assert {"tier", "points", "accuracy"} <= set(readonly)


def test_current_tier_follows_settings(settings, create_user):
    profile = get_profile(create_user())
    profile.points, profile.accuracy, profile.tier = 12_000, 100, Tier.T2
    profile.save()
    model_admin = site._registry[ContributorProfile]
    assert model_admin.current_tier(profile) == Tier.T2.label

    settings.MODERATION = {"TIERS": ((1, 1_000, 90), (2, 20_000, 95), (3, 50_000, 95))}

    assert model_admin.current_tier(profile) == Tier.T1.label
    assert model_admin.stored_tier(profile) == Tier.T2.label


def test_score_events_are_view_only(create_user):
    request = RequestFactory().get("/")
    request.user = create_user(is_superuser=True, is_staff=True)
    model_admin = site._registry[ScoreEvent]
    assert not model_admin.has_add_permission(request)
    assert not model_admin.has_change_permission(request)
    assert not model_admin.has_delete_permission(request)
    assert model_admin.has_view_permission(request)


def test_review_outcomes_are_read_only():
    # Set by the review code, which also scores them.
    changeset_readonly = set(site._registry[ChangeSet].readonly_fields)
    assert {"status", "reviewer", "reviewed_at", "points_awarded"} <= changeset_readonly
    flag_readonly = set(site._registry[Flag].readonly_fields)
    assert {"upheld", "resolved_by", "resolved_at"} <= flag_readonly

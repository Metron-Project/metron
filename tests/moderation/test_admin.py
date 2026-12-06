from django.contrib.admin.sites import site
from django.test import RequestFactory

from moderation.models import ContributorProfile, Tier
from moderation.services import get_profile


def test_admin_save_recalculates_tier(create_user):
    admin_user = create_user(is_superuser=True)
    profile = get_profile(create_user())
    assert profile.tier == Tier.T0
    model_admin = site._registry[ContributorProfile]
    request = RequestFactory().post("/")
    request.user = admin_user

    profile.points = 10_000
    profile.accuracy = 100
    model_admin.save_model(request, profile, form=None, change=True)

    profile.refresh_from_db()
    assert profile.tier == Tier.T2

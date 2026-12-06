from django.contrib.admin.sites import site

from moderation.models import ContributorProfile


def test_profile_scores_are_read_only():
    # Points and accuracy change only through score events; the tier is computed.
    readonly = site._registry[ContributorProfile].readonly_fields
    assert {"tier", "points", "accuracy"} <= set(readonly)

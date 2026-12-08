"""The canned feedback seeded for reviewers (#713)."""

from importlib import import_module

from django.apps import apps

from moderation.forms import ReviewCommentForm
from moderation.models import GuidelineIssue

seed_migration = import_module("moderation.migrations.0005_seed_guideline_issues")


def test_guidelines_are_seeded_and_offered(db):
    titles = {title for title, _anchor, _description in seed_migration.ENTRIES}

    seeded = GuidelineIssue.objects.filter(title__in=titles)

    assert seeded.count() == len(titles)
    assert {"Cover date vs. store date", "Credit roles"} <= titles
    for guideline in seeded:
        assert guideline.active
        assert guideline.url.startswith("/wiki/user-documentation/editing-guidelines/#wiki-toc-")
    offered = ReviewCommentForm().fields["guideline"].queryset
    assert set(seeded) <= set(offered)


def test_seeding_keeps_staff_edits(db):
    guideline = GuidelineIssue.objects.get(title="Credit roles")
    guideline.url = "/wiki/credits/"
    guideline.active = False
    guideline.save()

    seed_migration.seed(apps, None)

    guideline.refresh_from_db()
    assert (guideline.url, guideline.active) == ("/wiki/credits/", False)

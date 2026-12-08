"""Seed the canned feedback reviewers pick from (GuidelineIssue), each linking to its
section of the wiki's Editing Guidelines.

Existing entries with the same title are left as they are, so staff edits survive, and
unapplying the migration keeps them all: reviews may have used them.
"""

from django.db import migrations

GUIDELINES_URL = "/wiki/user-documentation/editing-guidelines/"

ENTRIES = (
    (
        "Cover date vs. store date",
        "cover-date",
        (
            "Use the cover date printed on the issue, not the in-store date. A cover date "
            "with only a month uses the 1st."
        ),
    ),
    (
        "Credit roles",
        "creators",
        (
            "Creators who only worked on the cover get the Cover role only, not interior "
            "roles such as Colorist."
        ),
    ),
    (
        "Description has spoilers or isn't the solicitation",
        "description",
        "Use the publisher's solicitation text, not a detailed synopsis.",
    ),
    (
        "Characters who don't appear",
        "characters",
        "Only add characters who appear in the issue, not in a flashback or mention.",
    ),
    (
        "Cover image",
        "cover-images",
        (
            "No preview images without the title, issue number or publisher, and no "
            "watermarks. Mark variant covers as such."
        ),
    ),
    (
        "Series name",
        "series-name",
        "The series name should match the issue's indicia.",
    ),
    (
        "Sort name",
        "sort-name",
        (
            'Drop leading articles so the series sorts with related ones, e.g. "Avengers" '
            'for "The Avengers".'
        ),
    ),
    (
        "Volume number",
        "volume-number",
        "Use the volume from the indicia or the publisher, checked against other databases.",
    ),
    (
        "Story titles",
        "story-title",
        "Separate the titles of an issue's stories with semicolons.",
    ),
    (
        "Copied text or missing attribution",
        "general",
        "Don't plagiarize. Summaries from Wikipedia need its URL in the Attribution field.",
    ),
    (
        "Content not accepted",
        "acceptable-content",
        "Only US-, UK- and Italian-based content is accepted for now, and no manga.",
    ),
    (
        "Collected edition reprints",
        "reprints",
        "List every reprinted issue, in order; each must already exist in the database.",
    ),
)


def seed(apps, schema_editor):
    GuidelineIssue = apps.get_model("moderation", "GuidelineIssue")
    for title, anchor, description in ENTRIES:
        GuidelineIssue.objects.get_or_create(
            title=title,
            defaults={
                "url": f"{GUIDELINES_URL}#wiki-toc-{anchor}",
                "description": description,
            },
        )


class Migration(migrations.Migration):
    dependencies = [
        ("moderation", "0004_review_notifications"),
    ]

    operations = [
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]

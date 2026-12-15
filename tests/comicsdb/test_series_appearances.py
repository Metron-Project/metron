"""The series a character, creator or universe appears in, with issue counts."""

from django.urls import reverse

from comicsdb.models import Credits, Issue, Series
from comicsdb.views.querysets import series_appearance_count, series_appearances
from tests.comicsdb.helpers import make_issue, make_series


def test_series_appearances_groups_issues_by_series(
    create_user, superman, fc_series, sandman_series
):
    user = create_user()
    for number in range(2):
        make_issue(fc_series, number, user).characters.add(superman)
    make_issue(sandman_series, 1, user).characters.add(superman)
    make_issue(sandman_series, 2, user)  # Superman isn't in this one.

    issues = Issue.objects.filter(characters=superman)
    rows = list(series_appearances(issues))

    assert series_appearance_count(issues) == 2
    assert [(row["slug"], row["issue_count"]) for row in rows] == sorted(
        [(fc_series.slug, 2), (sandman_series.slug, 1)],
        key=lambda pair: Series.objects.get(slug=pair[0]).sort_name,
    )
    assert rows[0].keys() >= {"name", "year_began", "slug", "series_type", "issue_count"}


def test_creator_detail_counts_issues_per_series(client, create_user, john_byrne, fc_series):
    user = create_user()
    for number in range(3):
        Credits.objects.create(issue=make_issue(fc_series, number, user), creator=john_byrne)

    resp = client.get(reverse("creator:detail", args=[john_byrne.slug]))

    assert resp.context["series_count"] == 1
    [row] = resp.context["credits"]
    assert row["slug"] == fc_series.slug
    assert row["issue_count"] == 3


def test_character_series_load_more(client, create_user, superman, single_issue_type, dc_comics):
    user = create_user()
    for index in range(32):
        series = make_series(f"Series {index:02}", dc_comics, single_issue_type, user)
        make_issue(series, 1, user).characters.add(superman)

    resp = client.get(reverse("character:series-load-more", args=[superman.slug]), {"offset": 30})

    assert [row["slug"] for row in resp.context["appearances"]] == ["series-30", "series-31"]
    assert resp.context["has_more"] is False

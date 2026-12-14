"""Counts the comicsdb detail pages show."""

import datetime as dt

from django.urls import reverse

from comicsdb.models import Character, Creator, Credits, Issue
from tests.comicsdb.helpers import make_issue


def test_publisher_detail_shows_series_count(client, dc_comics, fc_series, sandman_series):
    resp = client.get(reverse("publisher:detail", args=[dc_comics.slug]))
    assert resp.context["object"].series_count == 2
    assert "Number of Series:" in resp.content.decode()


def test_imprint_detail_shows_series_count(client, vertigo_imprint, sandman_series):
    resp = client.get(reverse("imprint:detail", args=[vertigo_imprint.slug]))
    assert resp.context["object"].series_count == 1
    assert "Number of Series:" in resp.content.decode()


def test_universe_detail_shows_issue_count(client, create_user, earth_2_universe, fc_series):
    user = create_user()
    for number in range(3):
        make_issue(fc_series, number, user).universes.add(earth_2_universe)
    resp = client.get(reverse("universe:detail", args=[earth_2_universe.slug]))
    content = resp.content.decode()
    assert "Number of Issues:" in content
    assert "First Appearance:" in content
    assert resp.context["series_count"] == 1


def test_team_detail_loads_one_page_of_members(client, create_user, teen_titans):
    user = create_user()
    for index in range(35):
        character = Character.objects.create(
            name=f"Member {index:02}", slug=f"member-{index}", edited_by=user, created_by=user
        )
        character.teams.add(teen_titans)

    resp = client.get(reverse("team:detail", args=[teen_titans.slug]))

    assert resp.context["member_count"] == 35
    assert len(resp.context["members"]) == 30


def test_first_appearance_breaks_cover_date_ties(create_user, superman, fc_series):
    """Issues sharing a cover date are ordered by store date, then number."""
    user = create_user()
    later = make_issue(fc_series, 2, user)
    first = make_issue(fc_series, 1, user)
    Issue.objects.filter(pk=later.pk).update(store_date=dt.date(2020, 1, 15))
    Issue.objects.filter(pk=first.pk).update(store_date=dt.date(2020, 1, 8))
    for issue in (later, first):
        issue.characters.add(superman)

    assert superman.first_appearance == first


def test_issue_detail_lists_creators_who_share_a_name(client, create_user, basic_issue):
    """Two different creators with the same name are both credited."""
    user = create_user()
    for slug in ("john-smith", "john-smith-1"):
        creator = Creator.objects.create(
            name="John Smith", slug=slug, edited_by=user, created_by=user
        )
        Credits.objects.create(issue=basic_issue, creator=creator)

    resp = client.get(reverse("issue:detail", args=[basic_issue.slug]))

    assert resp.context["credits_count"] == 2
    assert [credit.creator.slug for credit in resp.context["credits"]] == [
        "john-smith",
        "john-smith-1",
    ]

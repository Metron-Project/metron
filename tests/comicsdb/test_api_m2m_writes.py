"""Many-to-many writes through the Issue and Series API (ManyToManyWriteMixin)."""

from datetime import date

import pytest
from django.urls import reverse
from rest_framework import status

from comicsdb.models import Issue, Series
from comicsdb.models.genre import Genre


@pytest.fixture
def genres(db):
    return Genre.objects.create(name="Horror"), Genre.objects.create(name="Romance")


def _issue_url(issue):
    return reverse("api:issue-detail", kwargs={"pk": issue.pk})


def test_issue_create_sets_m2m(
    api_client_with_staff_credentials, fc_series, fc_arc, superman, earth_2_universe
):
    resp = api_client_with_staff_credentials.post(
        reverse("api:issue-list"),
        data={
            "series": fc_series.pk,
            "number": "99",
            "cover_date": date(2023, 1, 1),
            "arcs": [fc_arc.pk],
            "characters": [superman.pk],
            "universes": [earth_2_universe.pk],
        },
    )
    assert resp.status_code == status.HTTP_201_CREATED
    issue = Issue.objects.get(pk=resp.data["id"])
    assert list(issue.arcs.all()) == [fc_arc]
    assert list(issue.characters.all()) == [superman]
    assert list(issue.universes.all()) == [earth_2_universe]
    assert not issue.teams.exists()


def test_issue_patch_replaces_given_m2m_and_keeps_others(
    api_client_with_staff_credentials, issue_with_arc, fc_arc, superman, batman
):
    resp = api_client_with_staff_credentials.patch(
        _issue_url(issue_with_arc), data={"characters": [batman.pk]}, format="json"
    )
    assert resp.status_code == status.HTTP_200_OK
    assert list(issue_with_arc.characters.all()) == [batman]
    assert list(issue_with_arc.arcs.all()) == [fc_arc]  # left out, so kept


def test_issue_patch_can_clear_m2m(api_client_with_staff_credentials, issue_with_arc):
    resp = api_client_with_staff_credentials.patch(
        _issue_url(issue_with_arc), data={"arcs": []}, format="json"
    )
    assert resp.status_code == status.HTTP_200_OK
    assert not issue_with_arc.arcs.exists()


def test_issue_patch_history_record_holds_whole_edit(
    api_client_with_staff_credentials, issue_with_arc, superman, batman
):
    """The many-to-many write comes before save(), so the record save() makes
    holds the whole edit. save() first would make one pairing the new title
    with the old characters. (set() itself also records its remove and add
    steps, in either order.)"""
    before = set(issue_with_arc.history.values_list("history_id", flat=True))
    resp = api_client_with_staff_credentials.patch(
        _issue_url(issue_with_arc),
        data={"title": "New title", "characters": [batman.pk]},
        format="json",
    )
    assert resp.status_code == status.HTTP_200_OK
    records = list(issue_with_arc.history.exclude(history_id__in=before).order_by("history_id"))
    assert records
    assert all(record.title == "New title" for record in records)
    characters = [[c.character_id for c in r.characters.all()] for r in records]
    assert characters[-1] == [batman.pk]
    assert [superman.pk] not in characters


def test_series_create_sets_m2m(
    api_client_with_staff_credentials, single_issue_type, dc_comics, genres
):
    horror, romance = genres
    resp = api_client_with_staff_credentials.post(
        reverse("api:series-list"),
        data={
            "name": "The Wasp",
            "sort_name": "Wasp",
            "volume": 1,
            "year_began": 2023,
            "series_type": single_issue_type.pk,
            "status": Series.Status.COMPLETED,
            "publisher": dc_comics.pk,
            "genres": [horror.pk, romance.pk],
        },
        format="json",
    )
    assert resp.status_code == status.HTTP_201_CREATED
    series = Series.objects.get(pk=resp.data["id"])
    assert set(series.genres.all()) == {horror, romance}


def test_series_patch_replaces_given_m2m_and_keeps_others(
    api_client_with_staff_credentials, fc_series, bat_sups_series, genres
):
    horror, romance = genres
    fc_series.genres.add(horror)
    fc_series.associated.add(bat_sups_series)
    resp = api_client_with_staff_credentials.patch(
        reverse("api:series-detail", kwargs={"pk": fc_series.pk}),
        data={"genres": [romance.pk]},
        format="json",
    )
    assert resp.status_code == status.HTTP_200_OK
    assert list(fc_series.genres.all()) == [romance]
    assert list(fc_series.associated.all()) == [bat_sups_series]  # left out, so kept

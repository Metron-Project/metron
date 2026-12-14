"""Series cards, and the series detail page's navigation."""

import datetime as dt

import pytest
from django.urls import reverse

from comicsdb.models import Issue, Series
from comicsdb.views.querysets import series_card_queryset
from tests.comicsdb.helpers import count_queries, make_issue, make_series


def test_series_card_queryset_first_issue_image(create_user, fc_series):
    user = create_user()
    later = make_issue(fc_series, 2, user, cover_date=dt.date(2021, 1, 1))
    first = make_issue(fc_series, 1, user, cover_date=dt.date(2020, 1, 1))
    Issue.objects.filter(pk=first.pk).update(image="issue/first.jpg")
    Issue.objects.filter(pk=later.pk).update(image="issue/later.jpg")

    series = series_card_queryset(Series.objects.filter(pk=fc_series.pk)).get()

    assert series.first_issue_image == "issue/first.jpg"
    assert series.issue_count == 2


def test_series_card_queryset_without_issues(fc_series):
    series = series_card_queryset(Series.objects.filter(pk=fc_series.pk)).get()
    assert series.first_issue_image is None
    assert series.issue_count == 0


@pytest.mark.parametrize("url_name", ["series:list", "publisher:series", "imprint:series"])
def test_series_lists_take_no_query_per_series(
    client, create_user, dc_comics, vertigo_imprint, single_issue_type, url_name
):
    user = create_user()
    args = {
        "series:list": [],
        "publisher:series": [dc_comics.slug],
        "imprint:series": [vertigo_imprint.slug],
    }[url_name]
    url = reverse(url_name, args=args)

    def add_series(name):
        series = make_series(name, dc_comics, single_issue_type, user, imprint=vertigo_imprint)
        for number in range(3):
            make_issue(series, number, user)

    add_series("Series A")
    one = count_queries(client, url)
    for name in ("Series B", "Series C", "Series D"):
        add_series(name)
    assert count_queries(client, url) == one


def test_series_detail_navigation(client, create_user, dc_comics, single_issue_type):
    user = create_user()
    first = make_series("Aquaman", dc_comics, single_issue_type, user, year_began=1962)
    middle = make_series("Batman", dc_comics, single_issue_type, user, year_began=1940)
    make_series(
        "Batman", dc_comics, single_issue_type, user, slug="batman-2011", volume=2, year_began=2011
    )
    last = make_series("Catwoman", dc_comics, single_issue_type, user, year_began=1993)

    nav = client.get(reverse("series:detail", args=[middle.slug])).context["navigation"]
    assert nav["previous_series"] == first
    assert nav["next_series"].slug == "batman-2011"

    nav = client.get(reverse("series:detail", args=["batman-2011"])).context["navigation"]
    assert nav["previous_series"] == middle
    assert nav["next_series"] == last


def test_series_detail_navigation_same_name_and_year(
    client, create_user, dc_comics, single_issue_type, trade_paperback_type
):
    """Series that tie on name and year are ordered by id, not skipped."""
    user = create_user()
    first = make_series("Aquaman", dc_comics, single_issue_type, user, year_began=2011)
    single = make_series(
        "Batman", dc_comics, single_issue_type, user, slug="batman-single", year_began=2011
    )
    tpb = make_series(
        "Batman", dc_comics, trade_paperback_type, user, slug="batman-tpb", year_began=2011
    )
    last = make_series("Catwoman", dc_comics, single_issue_type, user, year_began=2011)

    def navigation(series):
        nav = client.get(reverse("series:detail", args=[series.slug])).context["navigation"]
        return nav["previous_series"], nav["next_series"]

    assert navigation(single) == (first, tpb)
    assert navigation(tpb) == (single, last)
    assert navigation(last) == (tpb, None)

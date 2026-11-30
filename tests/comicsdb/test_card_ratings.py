"""Average star ratings on the series and issue cards."""

from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from issue_ratings.models import IssueRating

NO_RATINGS = "No ratings yet"


@pytest.fixture
def rated_issue(basic_issue, create_user):
    for name, stars in (("first", 5), ("second", 4)):
        IssueRating.objects.create(issue=basic_issue, user=create_user(username=name), rating=stars)
    return basic_issue


def _issue_urls(issue):
    return [reverse("issue:list"), reverse("series:issue", args=[issue.series.slug])]


def _series_urls(issue):
    return [reverse("series:list"), reverse("publisher:series", args=[issue.series.publisher.slug])]


def test_issue_cards_show_average_rating(client, rated_issue):
    for url in _issue_urls(rated_issue):
        resp = client.get(url)
        [issue] = resp.context["issue_list"]
        assert (issue.average_rating, issue.rating_count) == (4.5, 2)
        assert "Average rating 4.5 out of 5 from 2 ratings" in resp.content.decode()


def test_series_cards_show_average_rating(client, rated_issue):
    for url in _series_urls(rated_issue):
        resp = client.get(url)
        [series] = resp.context["series_list"]
        assert (series.average_rating, series.rating_count) == (4.5, 2)
        assert "Average rating 4.5 out of 5 from 2 ratings" in resp.content.decode()


def test_unrated_cards_say_no_ratings_yet(client, basic_issue):
    for url in _issue_urls(basic_issue) + _series_urls(basic_issue):
        assert NO_RATINGS in client.get(url).content.decode()


def test_unreleased_issue_card_has_no_rating_row(client, basic_issue):
    basic_issue.store_date = timezone.localdate() + timedelta(days=30)
    basic_issue.save()
    for url in _issue_urls(basic_issue):
        content = client.get(url).content.decode()
        assert NO_RATINGS not in content
        assert 'class="card-rating ' not in content


def test_ratings_add_no_per_card_queries(client, rated_issue, create_user):
    url = reverse("issue:list")
    client.get(url)  # warm up caches
    with CaptureQueriesContext(connection) as queries:
        client.get(url)
    assert sum("issue_ratings_issuerating" in q["sql"] for q in queries) == 1

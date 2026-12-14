"""Helpers shared by the comicsdb view and query tests."""

import datetime as dt

from django.db import connection
from django.test.utils import CaptureQueriesContext

from comicsdb.models import Issue, Series

HTTP_200_OK = 200


def make_issue(series, number, user, cover_date=dt.date(2020, 1, 1)):
    return Issue.objects.create(
        series=series,
        number=str(number),
        cover_date=cover_date,
        edited_by=user,
        created_by=user,
    )


def make_series(name, publisher, series_type, user, **kwargs):
    return Series.objects.create(
        name=name,
        sort_name=name,
        slug=kwargs.pop("slug", name.lower().replace(" ", "-")),
        publisher=publisher,
        volume=kwargs.pop("volume", 1),
        year_began=kwargs.pop("year_began", 2000),
        series_type=series_type,
        edited_by=user,
        created_by=user,
        **kwargs,
    )


def count_queries(client, url):
    with CaptureQueriesContext(connection) as ctx:
        resp = client.get(url)
    assert resp.status_code == HTTP_200_OK
    return len(ctx)

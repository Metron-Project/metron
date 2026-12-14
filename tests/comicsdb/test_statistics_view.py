"""The statistics page and its cache."""

from django.core.cache import cache
from django.urls import reverse

from comicsdb.views.statistics import CACHE_PREFIX
from tests.comicsdb.helpers import HTTP_200_OK


def test_statistics_caches_under_its_prefix(client, basic_issue):
    cache.delete_many([f"{CACHE_PREFIX}issue_total", "issue_total"])

    resp = client.get(reverse("statistics"))

    assert resp.status_code == HTTP_200_OK
    assert resp.context["issues_total"] == 1
    assert cache.get(f"{CACHE_PREFIX}issue_total") == 1
    assert cache.get("issue_total") is None

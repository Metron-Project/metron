"""The statistics page and its cache."""

from django.core.cache import cache
from django.urls import reverse

from comicsdb.views import statistics
from tests.comicsdb.helpers import HTTP_200_OK


def test_statistics_caches_under_its_prefix(client, basic_issue):
    """Counts are cached under the page's prefix (unique to this test, see
    ``isolated_statistics_cache``)."""
    resp = client.get(reverse("statistics"))

    assert resp.status_code == HTTP_200_OK
    assert resp.context["issues_total"] == 1
    assert cache.get(f"{statistics.CACHE_PREFIX}issue_total") == 1

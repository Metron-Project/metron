from datetime import datetime

from chartkick.django import ColumnChart, PieChart
from django.core.cache import cache
from django.db.models import Count
from django.db.models.functions import TruncDate, TruncMonth, TruncYear
from django.shortcuts import render
from django.utils.dateformat import format as date_format
from django.utils.translation import gettext as _

from comicsdb.models import Arc, Character, Creator, Issue, Publisher, Series, Team

# Cache time to live is 30 minutes.
CACHE_TTL = 60 * 30
# The cache is shared with the rest of the site, so every key here starts with this.
CACHE_PREFIX = "statistics:"


def _cached(key: str, build):
    """Return the cached value for ``key``, building and caching it when missing."""
    key = CACHE_PREFIX + key
    value = cache.get(key)
    if value is None:
        value = build()
        cache.set(key, value, CACHE_TTL)
    return value


def _added_per(model, trunc, limit=None) -> list[dict]:
    """``model`` rows added per ``trunc`` period (``{"period", "c"}``), oldest first.

    With ``limit``, only the latest ``limit`` periods.
    """
    rows = (
        model.objects.annotate(period=trunc("created_on")).values("period").annotate(c=Count("pk"))
    )
    if limit is None:
        return list(rows.order_by("period"))
    return list(rows.order_by("-period")[:limit])[::-1]


def _create_year_count_dict() -> dict[str, int]:
    years = _cached("issues_per_year", lambda: _added_per(Issue, TruncYear))
    return {row["period"].strftime("%Y"): row["c"] for row in years}


def _create_pub_dict() -> dict[str, int]:
    publishers = _cached(
        "issues_per_publisher",
        lambda: list(
            Publisher.objects.annotate(num_issues=Count("series__issues")).values(
                "name", "num_issues"
            )
        ),
    )
    return {publisher["name"]: publisher["num_issues"] for publisher in publishers}


def _create_monthly_issue_dict() -> dict[str, int]:
    months = _cached("issues_per_month", lambda: _added_per(Issue, TruncMonth, 12))
    return {date_format(row["period"], "M"): row["c"] for row in months}


def _create_daily_issue_dict() -> dict[str, int]:
    days = _cached("issues_per_day", lambda: _added_per(Issue, TruncDate, 30))
    return {row["period"].strftime("%m/%d"): row["c"] for row in days}


def _create_creator_dict() -> dict[str, int]:
    months = _cached("creators_per_month", lambda: _added_per(Creator, TruncMonth, 12))
    return {date_format(row["period"], "M"): row["c"] for row in months}


def _create_character_dict() -> dict[str, int]:
    months = _cached("characters_per_month", lambda: _added_per(Character, TruncMonth, 12))
    return {date_format(row["period"], "M"): row["c"] for row in months}


#: The models counted for the page's totals, by the cache key of their count.
TOTAL_MODELS = {
    "publishers_total": Publisher,
    "series_total": Series,
    "issue_total": Issue,
    "characters_total": Character,
    "creators_total": Creator,
    "teams_total": Team,
    "arcs_total": Arc,
}


def statistics(request):
    update_time = _cached("update_time", datetime.now)

    # Resource totals, read from the cache in one round trip.
    cached = cache.get_many([CACHE_PREFIX + key for key in TOTAL_MODELS])
    totals = {}
    for key, model in TOTAL_MODELS.items():
        totals[key] = cached.get(CACHE_PREFIX + key)
        if totals[key] is None:
            totals[key] = model.objects.count()
            cache.set(CACHE_PREFIX + key, totals[key], CACHE_TTL)

    # Time based statistics
    pub_chart = PieChart(
        _create_pub_dict(),
        title=_("Percentage of Issues by Publisher"),
        thousands=",",
        legend=False,
    )
    year_chart = PieChart(
        _create_year_count_dict(), title=_("Number of Issues Added per Year"), thousands=","
    )
    daily_chart = ColumnChart(
        _create_daily_issue_dict(),
        title=_("Number of Issues for the last 30 days"),
        thousands=",",
    )
    monthly_chart = ColumnChart(
        _create_monthly_issue_dict(), title=_("Number of Issues Added by Month"), thousands=","
    )
    creator_chart = ColumnChart(
        _create_creator_dict(),
        title=_("Number of Creators Added by Month"),
        thousands=",",
    )
    character_chart = ColumnChart(
        _create_character_dict(),
        title=_("Number of Characters Added by Month"),
        thousands=",",
    )

    return render(
        request,
        "comicsdb/statistics.html",
        {
            "publisher_count": pub_chart,
            "year_count": year_chart,
            "daily_chart": daily_chart,
            "monthly_chart": monthly_chart,
            "creator_chart": creator_chart,
            "character_chart": character_chart,
            "publishers_total": totals["publishers_total"],
            "series_total": totals["series_total"],
            "issues_total": totals["issue_total"],
            "characters_total": totals["characters_total"],
            "creators_total": totals["creators_total"],
            "teams_total": totals["teams_total"],
            "arcs_total": totals["arcs_total"],
            "update_time": update_time,
        },
    )

"""Statistics and charts for a user's collection (stats page and API ``stats`` action)."""

from datetime import date, datetime, time, timedelta

from chartkick.django import BarChart, ColumnChart, PieChart
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate, TruncMonth
from django.utils import timezone
from django.utils.translation import gettext as _

from comicsdb.models.credits import ARTIST_ROLE_NAMES, WRITER_ROLE_NAMES, Credits
from user_collection.models import CollectionItem, ReadDate

TOP_CREATORS_LIMIT = 10
TOP_SERIES_LIMIT = 10
DAILY_READS_DAYS = 30
MONTHLY_READS_MONTHS = 12


def collection_summary(user) -> dict:
    """Totals, read/unread counts and the per-format breakdown for ``user``'s collection.

    ``total_value`` is the summed purchase price, or ``None`` when no item has one.
    ``format_counts`` is a queryset of ``{"book_format", "count"}`` rows.
    """
    queryset = CollectionItem.objects.filter(user=user)
    totals = queryset.aggregate(
        total_items=Count("id"),
        total_quantity=Sum("quantity"),
        total_value=Sum("purchase_price"),
        read_count=Count("id", filter=Q(is_read=True)),
        unread_count=Count("id", filter=Q(is_read=False)),
    )
    return {
        **totals,
        "total_quantity": totals["total_quantity"] or 0,
        "format_counts": queryset.values("book_format").annotate(count=Count("id")),
    }


def top_series(user):
    """The series ``user`` has the most collection items from."""
    return (
        CollectionItem.objects.filter(user=user)
        .values("issue__series__name", "issue__series__id")
        .annotate(count=Count("id"))
        .order_by("-count")[:TOP_SERIES_LIMIT]
    )


def _distribution_chart(rows, field, title, label=None):
    """Pie chart of ``{field, count}`` rows; ``label`` maps a raw value to its slice name."""
    label = label or (lambda value: value or _("Unknown"))
    return PieChart(
        {label(row[field]): row["count"] for row in rows},
        title=title,
        thousands=",",
        legend="bottom",
    )


def _count_by(queryset, field):
    return queryset.values(field).annotate(count=Count("id")).order_by("-count")


def _top_creators_chart(issue_ids, roles, title):
    """Bar chart of the creators credited (in ``roles``) on the most of ``issue_ids``."""
    rows = (
        Credits.objects.filter(issue_id__in=issue_ids, role__name__in=roles)
        .values("creator__name")
        .annotate(count=Count("issue", distinct=True))
        .order_by("-count")[:TOP_CREATORS_LIMIT]
    )
    return BarChart(
        {row["creator__name"]: row["count"] for row in rows},
        title=title,
        thousands=",",
        library={"scales": {"x": {"ticks": {"precision": 0}}}},
    )


def _start_of(day):
    """Midnight at the start of ``day`` in the current time zone."""
    return timezone.make_aware(datetime.combine(day, time.min))


def _recent_months(today, count):
    """The first days of the ``count`` months up to and including ``today``'s, oldest first."""
    current = today.year * 12 + today.month - 1  # months since year 0, January = 0
    return [
        date(index // 12, index % 12 + 1, 1) for index in range(current - count + 1, current + 1)
    ]


def _read_counts_since(user, start, trunc):
    """``{period: reads}`` for ``user``'s reads from ``start``, grouped by ``trunc``."""
    return dict(
        ReadDate.objects.filter(collection_item__user=user, read_date__gte=start)
        .annotate(period=trunc("read_date"))
        .order_by()
        .values("period")
        .annotate(count=Count("pk"))
        .values_list("period", "count")
    )


def daily_read_counts(user):
    """Reads per day over the last ``DAILY_READS_DAYS`` days, oldest first, zeros included."""
    today = timezone.localdate()
    days = [today - timedelta(days=i) for i in range(DAILY_READS_DAYS - 1, -1, -1)]
    counts = _read_counts_since(user, _start_of(days[0]), TruncDate)
    return {day: counts.get(day, 0) for day in days}


def monthly_read_counts(user):
    """Reads per month over the last ``MONTHLY_READS_MONTHS`` months, oldest first.

    Keyed by each month's first day; months without reads count 0.
    """
    months = _recent_months(timezone.localdate(), MONTHLY_READS_MONTHS)
    counts = _read_counts_since(user, _start_of(months[0]), TruncMonth)
    # TruncMonth on a DateTimeField gives aware datetimes in the current time zone.
    counts = {period.date(): count for period, count in counts.items()}
    return {month: counts.get(month, 0) for month in months}


def _reading_charts(user):
    """Column charts of issues read per day (last 30 days) and per month (last 12)."""
    daily_chart = ColumnChart(
        {day.strftime("%m/%d"): count for day, count in daily_read_counts(user).items()},
        title=_("Issues Read (Last 30 Days)"),
        thousands=",",
    )
    monthly_chart = ColumnChart(
        {month.strftime("%b %Y"): count for month, count in monthly_read_counts(user).items()},
        title=_("Issues Read (Last 12 Months)"),
        thousands=",",
    )
    return daily_chart, monthly_chart


def collection_charts(user, format_counts) -> dict:
    """The stats page charts, keyed by their template context names.

    ``format_counts`` is ``collection_summary(user)["format_counts"]``, reused
    for the format chart so it isn't queried separately.
    """
    queryset = CollectionItem.objects.filter(user=user)
    format_names = dict(CollectionItem.BookFormat.choices)
    issue_ids = queryset.values_list("issue_id", flat=True)
    daily_chart, monthly_chart = _reading_charts(user)

    return {
        "publisher_chart": _distribution_chart(
            _count_by(queryset, "issue__series__publisher__name"),
            "issue__series__publisher__name",
            _("Issues by Publisher"),
        ),
        "series_type_chart": _distribution_chart(
            _count_by(queryset, "issue__series__series_type__name"),
            "issue__series__series_type__name",
            _("Issues by Series Type"),
        ),
        "format_chart": _distribution_chart(
            format_counts,
            "book_format",
            _("Issues by Format"),
            label=lambda value: format_names.get(value, _("Unknown")),
        ),
        "reading_daily_chart": daily_chart,
        "reading_monthly_chart": monthly_chart,
        "top_writers_chart": _top_creators_chart(issue_ids, WRITER_ROLE_NAMES, _("Top Writers")),
        "top_artists_chart": _top_creators_chart(issue_ids, ARTIST_ROLE_NAMES, _("Top Artists")),
    }

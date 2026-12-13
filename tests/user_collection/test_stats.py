"""Tests for the reading-activity counts behind the collection stats charts."""

from datetime import date, datetime, time, timedelta

from django.utils import timezone

from user_collection.models import CollectionItem, ReadDate
from user_collection.stats import (
    DAILY_READS_DAYS,
    MONTHLY_READS_MONTHS,
    _recent_months,
    daily_read_counts,
    monthly_read_counts,
)


def _noon(day):
    """Midday on ``day`` in the current time zone, clear of any day boundary."""
    return timezone.make_aware(datetime.combine(day, time(12)))


def _read_on(item, *days):
    for day in days:
        ReadDate.objects.create(collection_item=item, read_date=_noon(day))


def _months_ago(today, months):
    index = today.year * 12 + today.month - 1 - months
    return date(index // 12, index % 12 + 1, 1)


class TestRecentMonths:
    def test_spans_a_year_boundary_oldest_first(self):
        months = _recent_months(date(2026, 2, 15), 12)

        assert len(months) == 12
        assert months[0] == date(2025, 3, 1)
        assert months[-2:] == [date(2026, 1, 1), date(2026, 2, 1)]

    def test_single_month_is_the_current_one(self):
        assert _recent_months(date(2026, 12, 31), 1) == [date(2026, 12, 1)]


class TestDailyReadCounts:
    def test_covers_the_last_30_days_with_zeros(self, collection_item):
        today = timezone.localdate()
        first_day = today - timedelta(days=DAILY_READS_DAYS - 1)
        _read_on(collection_item, today, today, first_day)

        counts = daily_read_counts(collection_item.user)

        assert len(counts) == DAILY_READS_DAYS
        assert list(counts) == sorted(counts)
        assert counts[today] == 2
        assert counts[first_day] == 1
        assert sum(counts.values()) == 3

    def test_ignores_reads_before_the_window(self, collection_item):
        today = timezone.localdate()
        _read_on(collection_item, today - timedelta(days=DAILY_READS_DAYS))

        assert sum(daily_read_counts(collection_item.user).values()) == 0

    def test_ignores_other_users_reads(
        self, collection_item, other_collection_user, collection_issue_1
    ):
        other_item = CollectionItem.objects.create(
            user=other_collection_user, issue=collection_issue_1
        )
        _read_on(other_item, timezone.localdate())

        assert sum(daily_read_counts(collection_item.user).values()) == 0


class TestMonthlyReadCounts:
    def test_covers_the_last_12_months_with_zeros(self, collection_item):
        today = timezone.localdate()
        oldest_month = _months_ago(today, MONTHLY_READS_MONTHS - 1)
        _read_on(collection_item, today, oldest_month)

        counts = monthly_read_counts(collection_item.user)

        assert len(counts) == MONTHLY_READS_MONTHS
        assert list(counts) == sorted(counts)
        assert next(iter(counts)) == oldest_month
        assert counts[today.replace(day=1)] == 1
        assert counts[oldest_month] == 1
        assert sum(counts.values()) == 2

    def test_ignores_reads_older_than_12_months(self, collection_item):
        # The old chart took the 12 most recent months *with reads*, so a read from
        # years ago still showed up under "Last 12 Months".
        today = timezone.localdate()
        _read_on(
            collection_item,
            _months_ago(today, MONTHLY_READS_MONTHS),
            _months_ago(today, 36),
        )

        counts = monthly_read_counts(collection_item.user)

        assert len(counts) == MONTHLY_READS_MONTHS
        assert sum(counts.values()) == 0

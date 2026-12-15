"""Fixtures for user_collection app tests."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from django.utils.text import slugify
from djmoney.money import Money

from comicsdb.models.issue import Issue
from comicsdb.models.publisher import Publisher
from comicsdb.models.series import Series
from user_collection.models import CollectionItem


@pytest.fixture
def collection_user(db, create_user):
    """Create a user for collection tests."""
    return create_user(username="collection_user")


@pytest.fixture
def other_collection_user(db, create_user):
    """Create another user for permission tests."""
    return create_user(username="other_collection_user")


@pytest.fixture
def collection_publisher(create_user):
    """Create a publisher for collection tests."""
    user = create_user()
    return Publisher.objects.create(
        name="Collection Publisher", slug="collection-publisher", edited_by=user, created_by=user
    )


@pytest.fixture
def collection_series(create_user, collection_publisher, single_issue_type):
    """Create a series for collection tests."""
    user = create_user()
    return Series.objects.create(
        name="Collection Series",
        slug="collection-series",
        publisher=collection_publisher,
        volume="1",
        year_began=2023,
        series_type=single_issue_type,
        status=Series.Status.ONGOING,
        edited_by=user,
        created_by=user,
    )


@pytest.fixture
def collection_issue_1(create_user, collection_series):
    """Create the first issue for collection tests."""
    user = create_user()
    return Issue.objects.create(
        series=collection_series,
        number="1",
        slug="collection-series-1",
        cover_date=date(2023, 1, 1),
        edited_by=user,
        created_by=user,
    )


@pytest.fixture
def collection_issue_2(create_user, collection_series):
    """Create the second issue for collection tests."""
    user = create_user()
    return Issue.objects.create(
        series=collection_series,
        number="2",
        slug="collection-series-2",
        cover_date=date(2023, 2, 1),
        edited_by=user,
        created_by=user,
    )


@pytest.fixture
def collection_item(collection_user, collection_issue_1):
    """Create a basic collection item."""
    return CollectionItem.objects.create(
        user=collection_user,
        issue=collection_issue_1,
        quantity=1,
        book_format=CollectionItem.BookFormat.PRINT,
    )


@pytest.fixture
def collection_item_with_details(collection_user, collection_issue_2):
    """Create a collection item with all fields populated."""
    return CollectionItem.objects.create(
        user=collection_user,
        issue=collection_issue_2,
        quantity=2,
        book_format=CollectionItem.BookFormat.BOTH,
        purchase_date=date(2023, 6, 15),
        purchase_price=Money(4.99, "USD"),
        purchase_store="Local Comic Shop",
        storage_location="Long Box 3",
        notes="First printing, signed by artist",
    )


@pytest.fixture
def collection_item_read(collection_user, collection_issue_1):
    """Create a collection item that has been read."""
    return CollectionItem.objects.create(
        user=collection_user,
        issue=collection_issue_1,
        quantity=1,
        book_format=CollectionItem.BookFormat.PRINT,
        is_read=True,
        date_read=datetime(2024, 6, 15, 12, 0, 0, tzinfo=UTC),
        rating=4,
    )


@pytest.fixture
def collection_item_professionally_graded(collection_user, collection_issue_2, create_user):
    """Create a collection item with a professional CGC grade."""
    # Need a different issue to avoid unique constraint
    user = create_user()
    issue = Issue.objects.create(
        series=collection_issue_2.series,
        number="200",
        slug="collection-series-200",
        cover_date=date(2023, 10, 1),
        edited_by=user,
        created_by=user,
    )

    return CollectionItem.objects.create(
        user=collection_user,
        issue=issue,
        quantity=1,
        book_format=CollectionItem.BookFormat.PRINT,
        grade=Decimal("9.8"),
        grading_company=CollectionItem.GradingCompany.CGC,
    )


@pytest.fixture
def collection_item_user_graded(collection_user, collection_issue_1, create_user):
    """Create a collection item with a user-assessed grade."""
    # Need a different issue to avoid unique constraint
    user = create_user()
    issue = Issue.objects.create(
        series=collection_issue_1.series,
        number="201",
        slug="collection-series-201",
        cover_date=date(2023, 11, 1),
        edited_by=user,
        created_by=user,
    )

    return CollectionItem.objects.create(
        user=collection_user,
        issue=issue,
        quantity=1,
        book_format=CollectionItem.BookFormat.PRINT,
        grade=Decimal("8.5"),
        # grading_company not specified - uses default="" for user-assessed grades
    )


@pytest.fixture
def create_collection_series(create_user, collection_publisher, single_issue_type):
    """Return a factory for more series from ``collection_publisher``."""
    user = create_user()

    def _create(name, year_began=2023):
        return Series.objects.create(
            name=name,
            slug=slugify(name),
            publisher=collection_publisher,
            volume="1",
            year_began=year_began,
            series_type=single_issue_type,
            status=Series.Status.ONGOING,
            edited_by=user,
            created_by=user,
        )

    return _create


@pytest.fixture
def create_collection_issue(create_user, collection_series):
    """Return a factory that adds an issue to ``series`` (default ``collection_series``)."""
    user = create_user()

    def _create(number, cover_date=date(2023, 1, 1), store_date=None, series=None):
        series = series or collection_series
        return Issue.objects.create(
            series=series,
            number=number,
            slug=f"{series.slug}-{number}",
            cover_date=cover_date,
            store_date=store_date,
            edited_by=user,
            created_by=user,
        )

    return _create

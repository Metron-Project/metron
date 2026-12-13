"""Collection operations shared by the web views and the API.

Covers bulk adding issues and finding the series and issues a user is missing.
"""

from django.db.models import Count, Exists, F, FilteredRelation, OuterRef, Q

from comicsdb.models.issue import Issue
from comicsdb.models.series import Series
from user_collection.models import CollectionItem


def add_issues_to_collection(user, issues, *, book_format, mark_as_read=False):
    """Add each of ``issues`` not already in ``user``'s collection.

    New items get quantity 1, ``book_format`` and, if ``mark_as_read``, are
    marked read. Only the given issues are checked for existing items, so this
    stays cheap however large the collection is.

    Returns:
        ``(added_count, skipped_count)``; skipped issues were already collected.
    """
    issues = list(issues)
    existing_ids = set(
        CollectionItem.objects.filter(
            user=user, issue_id__in=[issue.id for issue in issues]
        ).values_list("issue_id", flat=True)
    )
    new_items = [
        CollectionItem(
            user=user,
            issue=issue,
            quantity=1,
            book_format=book_format,
            is_read=mark_as_read,
        )
        for issue in issues
        if issue.id not in existing_ids
    ]
    CollectionItem.objects.bulk_create(new_items)
    return len(new_items), len(issues) - len(new_items)


def with_issue_counts(series, user):
    """Annotate ``series`` with ``total_issues``, ``owned_issues`` and ``missing_count``.

    Each issue is joined only to ``user``'s own item for it, of which there is at
    most one (``CollectionItem`` is unique per user and issue), so the counts need
    no ``DISTINCT`` and other users' collections are never read.
    """
    return (
        series.alias(
            user_items=FilteredRelation(
                "issues__in_collections",
                condition=Q(issues__in_collections__user=user),
            )
        )
        .annotate(total_issues=Count("issues"), owned_issues=Count("user_items"))
        .annotate(missing_count=F("total_issues") - F("owned_issues"))
    )


def series_with_missing_issues(user):
    """The series ``user`` owns some but not all issues of, most missing issues first.

    Only the series ``user`` has items in are counted, not the whole catalogue.
    """
    owned_series_ids = CollectionItem.objects.filter(user=user).values("issue__series_id")
    return (
        with_issue_counts(Series.objects.filter(id__in=owned_series_ids), user)
        .filter(missing_count__gt=0)
        .select_related("publisher", "series_type", "imprint")
        .order_by("-missing_count", "sort_name", "pk")
    )


def missing_issues_in_series(user, series_id):
    """The issues of the series ``series_id`` that ``user`` doesn't own, oldest first."""
    owned = CollectionItem.objects.filter(user=user, issue_id=OuterRef("pk"))
    return (
        Issue.objects.filter(series_id=series_id)
        .exclude(Exists(owned))
        .select_related("series", "series__publisher", "series__series_type")
        .order_by("cover_date", "number", "pk")
    )

"""Average issue-rating annotations shared by the series and issue views.

Subqueries (rather than joins) keep these independent of whatever filtering, grouping
or ordering the calling queryset already does.
"""

from django.db.models import Avg, Count, DecimalField, OuterRef, QuerySet, Subquery

from issue_ratings.models import IssueRating


def _annotate_ratings(queryset: QuerySet, lookup: str) -> QuerySet:
    ratings = IssueRating.objects.filter(**{lookup: OuterRef("pk")}).values(lookup)
    average = Avg("rating", output_field=DecimalField(max_digits=3, decimal_places=2))
    return queryset.annotate(
        average_rating=Subquery(ratings.annotate(avg=average).values("avg")),
        rating_count=Subquery(ratings.annotate(count=Count("pk")).values("count")),
    )


def annotate_issue_ratings(queryset: QuerySet) -> QuerySet:
    """Add ``average_rating`` and ``rating_count`` to an Issue queryset."""
    return _annotate_ratings(queryset, "issue")


def annotate_series_ratings(queryset: QuerySet) -> QuerySet:
    """Add ``average_rating`` and ``rating_count``, across all issues, to a Series queryset."""
    return _annotate_ratings(queryset, "issue__series")

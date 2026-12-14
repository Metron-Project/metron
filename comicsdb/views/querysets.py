"""Queryset building blocks shared by the comicsdb views."""

from django.db.models import Count, F, IntegerField, Model, OuterRef, QuerySet, Subquery
from django.db.models.functions import Coalesce

from comicsdb.models.issue import Issue
from comicsdb.views.issue_list_helpers import apply_sort
from comicsdb.views.rating_annotations import annotate_issue_ratings, annotate_series_ratings


def count_subquery(model: type[Model], lookup: str) -> Coalesce:
    """Count the ``model`` rows whose ``lookup`` points at the outer row, 0 when none.

    e.g. ``Publisher.objects.annotate(series_count=count_subquery(Series, "publisher"))``.
    A subquery, unlike a ``Count`` join, stays independent of the outer queryset's
    filtering and of any other count annotated next to it.
    """
    counts = (
        model.objects.filter(**{lookup: OuterRef("pk")})
        .order_by()
        .values(lookup)
        .annotate(count=Count("pk"))
        .values("count")
    )
    return Coalesce(Subquery(counts, output_field=IntegerField()), 0)


def first_issue_image() -> Subquery:
    """The cover image name of the outer Series' first issue (``None`` without issues).

    Used by the series cards and detail page in place of loading every issue of the
    series. Issues are ordered as ``Issue.Meta.ordering`` orders them within one series.
    """
    return Subquery(
        Issue.objects.filter(series=OuterRef("pk"))
        .order_by("cover_date", "store_date", "number", "id")
        .values("image")[:1]
    )


def issue_card_queryset(queryset: QuerySet, request) -> QuerySet:
    """Prepare an Issue queryset for ``partials/issue_card_grid.html``, sorted for ``request``.

    Loads what the card shows (series, its type and publisher) and the rating annotations,
    then applies the sort chosen in the issue sort dropdown.
    """
    queryset = queryset.select_related("series", "series__series_type", "series__publisher")
    return apply_sort(annotate_issue_ratings(queryset), request)


def series_card_queryset(queryset: QuerySet) -> QuerySet:
    """Prepare a Series queryset for ``partials/series_card_grid.html``.

    Adds what each card shows: the publisher, the issue count, the first issue's cover
    (``first_issue_image``) and the rating annotations.
    """
    return annotate_series_ratings(
        queryset.select_related("series_type", "publisher").annotate(
            issue_count=count_subquery(Issue, "series"),
            first_issue_image=first_issue_image(),
        )
    )


def series_appearances(issues: QuerySet) -> QuerySet:
    """Group ``issues`` by series: one dict per series, with its issue count.

    Each row has ``name``, ``year_began``, ``slug``, ``series_type`` (the type's id) and
    ``issue_count``, ordered as series are listed elsewhere.
    """
    return (
        issues.order_by()
        .values("series")
        .annotate(
            name=F("series__name"),
            year_began=F("series__year_began"),
            slug=F("series__slug"),
            series_type=F("series__series_type"),
            issue_count=Count("id"),
        )
        .order_by("series__sort_name", "series__year_began", "series")
    )


def series_appearance_count(issues: QuerySet) -> int:
    """How many rows ``series_appearances(issues)`` has."""
    return issues.order_by().values("series").distinct().count()

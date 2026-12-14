"""Queryset building blocks shared by the comicsdb views."""

from django.db.models import Count, IntegerField, Model, OuterRef, Subquery
from django.db.models.functions import Coalesce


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

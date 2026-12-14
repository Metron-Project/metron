import logging

from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.shortcuts import get_object_or_404
from django.urls import reverse_lazy
from django.views.generic import DetailView, ListView
from django.views.generic.edit import CreateView, DeleteView, UpdateView

from comicsdb.forms.publisher import PublisherForm
from comicsdb.models.imprint import Imprint
from comicsdb.models.issue import Issue
from comicsdb.models.publisher import Publisher
from comicsdb.models.series import Series
from comicsdb.models.universe import Universe
from comicsdb.views.constants import DETAIL_PAGINATE_BY, PAGINATE_BY
from comicsdb.views.history import ATTRIBUTION_HISTORY, HistoryListView
from comicsdb.views.mixins import (
    AttributionCreateMixin,
    AttributionUpdateMixin,
    LazyLoadMixin,
    NavigationMixin,
    SearchMixin,
    SlugRedirectView,
)
from comicsdb.views.querysets import count_subquery
from comicsdb.views.rating_annotations import annotate_series_ratings
from moderation.mixins import ModerationMixin

LOGGER = logging.getLogger(__name__)


def _imprints(publisher: Publisher):
    """The publisher's imprints, each with its ``series_count``."""
    return publisher.imprints.annotate(series_count=count_subquery(Series, "imprint"))


def _universes(publisher: Publisher):
    """The publisher's universes, each with its ``issue_count``."""
    return publisher.universes.annotate(issue_count=count_subquery(Issue, "universes"))


class PublisherList(ListView):
    model = Publisher
    paginate_by = PAGINATE_BY
    queryset = Publisher.objects.annotate(
        series_count=count_subquery(Series, "publisher")
    ).order_by("name")


class PublisherSeriesList(ListView):
    template_name = "comicsdb/series_list.html"
    paginate_by = PAGINATE_BY

    def get_queryset(self):
        self.publisher = get_object_or_404(Publisher, slug=self.kwargs["slug"])
        return annotate_series_ratings(
            Series.objects.select_related("series_type")
            .filter(publisher=self.publisher)
            .prefetch_related("issues")
            .annotate(issue_count=count_subquery(Issue, "series"))
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["title"] = self.publisher
        return context


class PublisherDetail(NavigationMixin, DetailView):
    model = Publisher
    # Imprints and universes are paginated: only their counts and first page are loaded.
    queryset = Publisher.objects.select_related("edited_by").annotate(
        series_count=count_subquery(Series, "publisher"),
        imprint_count=count_subquery(Imprint, "publisher"),
        universe_count=count_subquery(Universe, "publisher"),
    )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        publisher = context["object"]

        context["imprint_count"] = publisher.imprint_count
        context["universe_count"] = publisher.universe_count
        if publisher.imprint_count:
            context["imprints"] = _imprints(publisher)[:DETAIL_PAGINATE_BY]
        if publisher.universe_count:
            context["universes"] = _universes(publisher)[:DETAIL_PAGINATE_BY]

        return context


class PublisherDetailRedirect(SlugRedirectView):
    model = Publisher
    url_name = "publisher:detail"


class SearchPublisherList(SearchMixin, PublisherList):
    def get_search_fields(self):
        return ["name__icontains", "alt_names__joined__icontains"]


class PublisherCreate(ModerationMixin, AttributionCreateMixin, LoginRequiredMixin, CreateView):
    model = Publisher
    form_class = PublisherForm
    template_name = "comicsdb/model_with_attribution_form.html"
    title = "Add Publisher"


class PublisherUpdate(ModerationMixin, AttributionUpdateMixin, LoginRequiredMixin, UpdateView):
    model = Publisher
    form_class = PublisherForm
    template_name = "comicsdb/model_with_attribution_form.html"
    attribution_field = "publishers"


class PublisherDelete(PermissionRequiredMixin, DeleteView):
    model = Publisher
    template_name = "comicsdb/confirm_delete.html"
    permission_required = "comicsdb.delete_publisher"
    success_url = reverse_lazy("publisher:list")


class PublisherHistory(HistoryListView):
    model = Publisher
    related_histories = [ATTRIBUTION_HISTORY]


class PublisherImprintsLoadMore(LazyLoadMixin):
    """HTMX endpoint for lazy loading more imprints."""

    model = Publisher
    relation_name = "imprints"
    template_name = "comicsdb/partials/publisher_imprint_items.html"
    context_object_name = "imprints"
    slug_context_name = "publisher_slug"

    def get_queryset(self, parent_object, offset, limit):
        return _imprints(parent_object)[offset : offset + limit]


class PublisherUniversesLoadMore(LazyLoadMixin):
    """HTMX endpoint for lazy loading more universes."""

    model = Publisher
    relation_name = "universes"
    template_name = "comicsdb/partials/publisher_universe_items.html"
    context_object_name = "universes"
    slug_context_name = "publisher_slug"

    def get_queryset(self, parent_object, offset, limit):
        return _universes(parent_object)[offset : offset + limit]

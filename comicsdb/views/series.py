import logging

from django.conf import global_settings
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.urls import reverse_lazy
from django.views.generic import DetailView, ListView
from django.views.generic.edit import CreateView, DeleteView, UpdateView

from comicsdb.filters.series import SeriesViewFilter
from comicsdb.forms.series import SeriesForm
from comicsdb.models import Issue, Series, SeriesType
from comicsdb.views.constants import PAGINATE_BY
from comicsdb.views.history import ATTRIBUTION_HISTORY, HistoryListView
from comicsdb.views.mixins import (
    AttributionCreateMixin,
    AttributionUpdateMixin,
    SlugRedirectView,
    SortableIssueListMixin,
)
from comicsdb.views.querysets import (
    count_subquery,
    first_issue_image,
    issue_card_queryset,
    series_card_queryset,
)
from comicsdb.views.rating_annotations import annotate_series_ratings
from comicsdb.views.series_list_helpers import build_active_filters
from moderation.mixins import ModerationMixin
from pull_list.models import PullListSeries

LOGGER = logging.getLogger(__name__)


class SeriesList(ListView):
    model = Series
    paginate_by = PAGINATE_BY

    def get_queryset(self):
        queryset = series_card_queryset(Series.objects.all())
        return SeriesViewFilter(self.request.GET, queryset=queryset).qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        series_types = list(SeriesType.objects.values("id", "name").order_by("name"))
        context["series_types"] = series_types
        context["status_choices"] = Series.Status.choices
        context["language_choices"] = global_settings.LANGUAGES
        context["has_active_filters"] = any(key != "page" for key in self.request.GET)
        type_names = {str(t["id"]): t["name"] for t in series_types}
        context["active_filters"] = build_active_filters(self.request, type_names=type_names)
        return context


class SeriesIssueList(SortableIssueListMixin, ListView):
    template_name = "comicsdb/issue_list.html"
    paginate_by = PAGINATE_BY

    def get_queryset(self):
        self.series = get_object_or_404(Series, slug=self.kwargs["slug"])
        return issue_card_queryset(self.series.issues.all(), self.request)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["title"] = self.series
        return context


class SeriesDetail(DetailView):
    model = Series
    queryset = annotate_series_ratings(
        Series.objects.select_related("publisher", "imprint", "edited_by", "series_type").annotate(
            issue_count=count_subquery(Issue, "series"),
            first_issue_image=first_issue_image(),
        )
    )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        series = self.object

        # Neighbours in (sort_name, year_began, id) order: a series with the same name
        # comes before one with the next name, and id breaks a tie on name and year (e.g.
        # a single-issue and a TPB series of the same name begun the same year).
        qs = Series.objects.order_by("sort_name", "year_began", "id")
        same_name = qs.filter(sort_name=series.sort_name)
        later = Q(year_began__gt=series.year_began) | Q(
            year_began=series.year_began, id__gt=series.id
        )
        earlier = Q(year_began__lt=series.year_began) | Q(
            year_began=series.year_began, id__lt=series.id
        )
        next_series = (
            same_name.filter(later).first() or qs.filter(sort_name__gt=series.sort_name).first()
        )
        previous_series = (
            same_name.filter(earlier).last() or qs.filter(sort_name__lt=series.sort_name).last()
        )

        # Top 10 creator credits for series. Might be worthwhile to exclude editors, etc.
        creators = (
            series.issues.values("creators__name", "creators__image", "creators__slug")
            .order_by("creators")
            .annotate(count=Count("creators"))
            .order_by("-count", "creators__name")
            .filter(count__gte=1)[:12]
        )

        # Top 10 character appearances for series.
        characters = (
            series.issues.values("characters__name", "characters__image", "characters__slug")
            .order_by("characters")
            .annotate(count=Count("characters"))
            .order_by("-count", "characters__name")
            .filter(count__gte=1)[:12]
        )

        context["navigation"] = {
            "next_series": next_series,
            "previous_series": previous_series,
        }
        context["creators"] = creators
        context["characters"] = characters

        if self.request.user.is_authenticated:
            context["on_pull_list"] = PullListSeries.objects.filter(
                pull_list__user=self.request.user,
                series=series,
            ).exists()

        return context


class SeriesDetailRedirect(SlugRedirectView):
    model = Series
    url_name = "series:detail"


class SearchSeriesList(SeriesList):
    """
    Legacy search view that redirects to the main list view.
    Kept for backward compatibility with existing bookmarks/links.
    The main SeriesList view now handles all filtering.
    """


class SeriesCreate(ModerationMixin, AttributionCreateMixin, LoginRequiredMixin, CreateView):
    model = Series
    form_class = SeriesForm
    template_name = "comicsdb/model_with_attribution_form.html"
    title = "Add Series"


class SeriesUpdate(ModerationMixin, AttributionUpdateMixin, LoginRequiredMixin, UpdateView):
    model = Series
    form_class = SeriesForm
    template_name = "comicsdb/model_with_attribution_form.html"
    attribution_field = "series"


class SeriesDelete(PermissionRequiredMixin, DeleteView):
    model = Series
    template_name = "comicsdb/confirm_delete.html"
    permission_required = "comicsdb.delete_series"
    success_url = reverse_lazy("series:list")


class SeriesHistory(HistoryListView):
    model = Series
    related_histories = [ATTRIBUTION_HISTORY]

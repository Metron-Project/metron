import logging

from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.db.models import Count, OuterRef, Subquery
from django.shortcuts import get_object_or_404
from django.urls import reverse_lazy
from django.views.generic import DetailView, ListView
from django.views.generic.edit import CreateView, DeleteView, UpdateView

from comicsdb.forms.arc import ArcForm
from comicsdb.models.arc import Arc
from comicsdb.models.issue import Issue
from comicsdb.views.constants import DETAIL_PAGINATE_BY, PAGINATE_BY
from comicsdb.views.history import ATTRIBUTION_HISTORY, HistoryListView
from comicsdb.views.issue_list_helpers import apply_sort
from comicsdb.views.mixins import (
    AttributionCreateMixin,
    AttributionUpdateMixin,
    LazyLoadMixin,
    NavigationMixin,
    SearchMixin,
    SlugRedirectView,
    SortableIssueListMixin,
)
from comicsdb.views.rating_annotations import annotate_issue_ratings
from moderation.mixins import ModerationMixin

LOGGER = logging.getLogger(__name__)

_issue_count_sq = (
    Issue.objects.filter(arcs=OuterRef("pk"))
    .values("arcs")
    .annotate(count=Count("pk"))
    .values("count")
)


class ArcList(ListView):
    model = Arc
    paginate_by = PAGINATE_BY
    queryset = Arc.objects.annotate(issue_count=Subquery(_issue_count_sq)).order_by("name")


class ArcIssueList(SortableIssueListMixin, ListView):
    template_name = "comicsdb/issue_list.html"
    paginate_by = PAGINATE_BY

    def get_queryset(self):
        self.arc = get_object_or_404(Arc, slug=self.kwargs["slug"])
        queryset = self.arc.issues.all().select_related("series", "series__series_type")
        return apply_sort(annotate_issue_ratings(queryset), self.request)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["title"] = self.arc
        return context


class ArcDetail(NavigationMixin, DetailView):
    model = Arc
    queryset = Arc.objects.select_related("edited_by").annotate(
        issue_count=Subquery(_issue_count_sq)
    )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        arc = context["object"]

        issue_count = arc.issue_count or 0
        context["issue_count"] = issue_count

        if issue_count > 0:
            issues_qs = arc.issues.order_by(
                "cover_date", "store_date", "series__sort_name", "number"
            ).select_related("series")
            context["issues"] = issues_qs[:DETAIL_PAGINATE_BY]

        return context


class ArcDetailRedirect(SlugRedirectView):
    model = Arc
    url_name = "arc:detail"


class SearchArcList(SearchMixin, ArcList):
    pass


class ArcCreate(ModerationMixin, AttributionCreateMixin, LoginRequiredMixin, CreateView):
    model = Arc
    form_class = ArcForm
    template_name = "comicsdb/model_with_attribution_form.html"
    title = "Add Story Arc"


class ArcUpdate(ModerationMixin, AttributionUpdateMixin, LoginRequiredMixin, UpdateView):
    model = Arc
    form_class = ArcForm
    template_name = "comicsdb/model_with_attribution_form.html"
    attribution_field = "arcs"


class ArcDelete(PermissionRequiredMixin, DeleteView):
    model = Arc
    template_name = "comicsdb/confirm_delete.html"
    permission_required = "comicsdb.delete_arc"
    success_url = reverse_lazy("arc:list")


class ArcHistory(HistoryListView):
    model = Arc
    related_histories = [ATTRIBUTION_HISTORY]


class ArcIssuesLoadMore(LazyLoadMixin):
    """HTMX endpoint for lazy loading more arc issues."""

    model = Arc
    relation_name = None  # Custom query with ordering and select_related
    template_name = "comicsdb/partials/arc_issue_items.html"
    context_object_name = "issues"
    slug_context_name = "arc_slug"

    def get_queryset(self, parent_object, offset, limit):
        """Custom query with ordering and select_related."""
        issues_qs = parent_object.issues.order_by(
            "cover_date", "store_date", "series__sort_name", "number"
        ).select_related("series")
        return issues_qs[offset : offset + limit]

    def get_total_count(self, parent_object):
        """Get total count of issues."""
        return parent_object.issues.count()

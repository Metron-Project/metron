import logging

from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.shortcuts import get_object_or_404
from django.urls import reverse_lazy
from django.views.generic import DetailView, ListView
from django.views.generic.edit import CreateView, DeleteView, UpdateView

from comicsdb.forms.arc import ArcForm
from comicsdb.models.arc import Arc
from comicsdb.models.issue import Issue
from comicsdb.views.constants import DETAIL_PAGINATE_BY, PAGINATE_BY
from comicsdb.views.history import ATTRIBUTION_HISTORY, HistoryListView
from comicsdb.views.mixins import (
    AttributionCreateMixin,
    AttributionUpdateMixin,
    LazyLoadMixin,
    NavigationMixin,
    SearchMixin,
    SlugRedirectView,
    SortableIssueListMixin,
)
from comicsdb.views.querysets import count_subquery, issue_card_queryset
from moderation.mixins import ModerationMixin

LOGGER = logging.getLogger(__name__)


def _arc_issues(arc: Arc):
    """The arc's issues in reading order, for its detail page and load-more."""
    return arc.issues.order_by(
        "cover_date", "store_date", "series__sort_name", "number", "id"
    ).select_related("series")


class ArcList(ListView):
    model = Arc
    paginate_by = PAGINATE_BY
    queryset = Arc.objects.annotate(issue_count=count_subquery(Issue, "arcs")).order_by("name")


class ArcIssueList(SortableIssueListMixin, ListView):
    template_name = "comicsdb/issue_list.html"
    paginate_by = PAGINATE_BY

    def get_queryset(self):
        self.arc = get_object_or_404(Arc, slug=self.kwargs["slug"])
        return issue_card_queryset(self.arc.issues.all(), self.request)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["title"] = self.arc
        return context


class ArcDetail(NavigationMixin, DetailView):
    model = Arc
    queryset = Arc.objects.select_related("edited_by").annotate(
        issue_count=count_subquery(Issue, "arcs")
    )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        arc = context["object"]

        context["issue_count"] = arc.issue_count
        if arc.issue_count:
            context["issues"] = _arc_issues(arc)[:DETAIL_PAGINATE_BY]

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
        return _arc_issues(parent_object)[offset : offset + limit]

    def get_total_count(self, parent_object):
        """Get total count of issues."""
        return parent_object.issues.count()

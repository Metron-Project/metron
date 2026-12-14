import logging

from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.shortcuts import get_object_or_404
from django.urls import reverse_lazy
from django.views.generic import DetailView, ListView
from django.views.generic.edit import CreateView, DeleteView, UpdateView

from comicsdb.forms.team import TeamForm
from comicsdb.models import Character, Issue
from comicsdb.models.team import Team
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
from comicsdb.views.querysets import count_subquery
from comicsdb.views.rating_annotations import annotate_issue_ratings
from moderation.mixins import ModerationMixin

LOGGER = logging.getLogger(__name__)


class TeamList(ListView):
    model = Team
    paginate_by = PAGINATE_BY
    queryset = Team.objects.annotate(issue_count=count_subquery(Issue, "teams"))


class TeamIssueList(SortableIssueListMixin, ListView):
    paginate_by = PAGINATE_BY
    template_name = "comicsdb/issue_list.html"

    def get_queryset(self):
        self.team = get_object_or_404(Team, slug=self.kwargs["slug"])
        queryset = self.team.issues.all().select_related("series", "series__series_type")
        return apply_sort(annotate_issue_ratings(queryset), self.request)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["title"] = self.team
        return context


class TeamDetail(NavigationMixin, DetailView):
    model = Team
    queryset = Team.objects.select_related("edited_by").annotate(
        issue_count=count_subquery(Issue, "teams"),
        member_count=count_subquery(Character, "teams"),
    )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        team = self.object

        # Only the first page of members is loaded; the rest come from TeamMembersLoadMore.
        context["member_count"] = team.member_count
        if team.member_count:
            context["members"] = team.characters.all()[:DETAIL_PAGINATE_BY]

        return context


class TeamDetailRedirect(SlugRedirectView):
    model = Team
    url_name = "team:detail"


class SearchTeamList(SearchMixin, TeamList):
    pass


class TeamCreate(ModerationMixin, AttributionCreateMixin, LoginRequiredMixin, CreateView):
    model = Team
    form_class = TeamForm
    template_name = "comicsdb/model_with_attribution_form.html"
    title = "Add Team"


class TeamUpdate(ModerationMixin, AttributionUpdateMixin, LoginRequiredMixin, UpdateView):
    model = Team
    form_class = TeamForm
    template_name = "comicsdb/model_with_attribution_form.html"
    attribution_field = "teams"


class TeamDelete(PermissionRequiredMixin, DeleteView):
    model = Team
    template_name = "comicsdb/confirm_delete.html"
    permission_required = "comicsdb.delete_team"
    success_url = reverse_lazy("team:list")


class TeamHistory(HistoryListView):
    model = Team
    related_histories = [ATTRIBUTION_HISTORY]


class TeamMembersLoadMore(LazyLoadMixin):
    """HTMX endpoint for lazy loading more team members."""

    model = Team
    relation_name = "characters"
    template_name = "comicsdb/partials/team_member_items.html"
    context_object_name = "members"
    slug_context_name = "team_slug"

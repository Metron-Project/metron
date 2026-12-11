import logging
from datetime import date

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.core.exceptions import ObjectDoesNotExist
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, DecimalField, Prefetch
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.template.loader import render_to_string
from django.urls import reverse, reverse_lazy
from django.utils.translation import gettext as _
from django.views import View
from django.views.generic import DetailView, ListView
from django.views.generic.edit import CreateView, DeleteView, UpdateView

from comicsdb.filters.issue import IssueViewFilter
from comicsdb.forms.attribution import AttributionFormSet
from comicsdb.forms.credits import CreditsFormSet
from comicsdb.forms.issue import MINIMUM_YEAR, IssueForm
from comicsdb.forms.variant import VariantFormset
from comicsdb.models import Credits, Issue, Role
from comicsdb.models.attribution import Attribution
from comicsdb.models.variant import Variant
from comicsdb.release_week import release_week_bounds
from comicsdb.services import (
    CreditDuplicationBlockedError,
    ReprintContent,
    apply_reprint_content,
    collect_reprint_content,
    copy_credits,
    credit_duplication_source,
    reprint_sync_blocker,
    split_variant_cover_credits,
    supports_credit_duplication,
    supports_reprint_sync,
)
from comicsdb.views.constants import DETAIL_PAGINATE_BY, PAGINATE_BY
from comicsdb.views.history import ATTRIBUTION_HISTORY, HistoryListView
from comicsdb.views.issue_list_helpers import apply_sort
from comicsdb.views.mixins import (
    FilterableIssueListMixin,
    FormsetEditMixin,
    LazyLoadMixin,
    SlugRedirectView,
)
from comicsdb.views.rating_annotations import annotate_issue_ratings
from issue_ratings.models import IssueRating
from moderation import held, permissions
from moderation.mixins import ModerationMixin
from wish_list.models import WishListItem

LOGGER = logging.getLogger(__name__)


class IssueList(FilterableIssueListMixin, ListView):
    model = Issue
    paginate_by = PAGINATE_BY

    def get_queryset(self):
        queryset = Issue.objects.select_related(
            "series", "series__series_type", "series__publisher"
        )
        queryset = annotate_issue_ratings(queryset)
        # Apply filters
        filtered = IssueViewFilter(self.request.GET, queryset=queryset)
        return apply_sort(filtered.qs, self.request)


class IssueDetail(DetailView):
    model = Issue
    queryset = (
        Issue.objects.select_related(
            "series", "series__publisher", "series__series_type", "rating", "edited_by"
        )
        .defer(
            "created_on",
            "cover_hash",
            "series__desc",
            "series__modified",
            "series__created_on",
            "series__publisher__desc",
            "series__publisher__modified",
            "series__publisher__image",
            "series__publisher__founded",
            "series__publisher__created_on",
            "series__series_type__notes",
            "series__series_type__modified",
            "rating__description",
        )
        .prefetch_related(
            Prefetch(
                "reprints",
                queryset=Issue.objects.select_related("series", "series__series_type")
                .defer(
                    "title",
                    "alt_number",
                    "desc",
                    "modified",
                    "name",
                    "price",
                    "rating",
                    "store_date",
                    "sku",
                    "isbn",
                    "upc",
                    "page",
                    "image",
                    "cover_hash",
                    "cv_id",
                    "gcd_id",
                    "created_by_id",
                    "edited_by_id",
                    "series__desc",
                    "series__cv_id",
                    "series__modified",
                    "series__created_on",
                    "series__year_end",
                    "series__series_type__notes",
                    "series__series_type__modified",
                )
                .order_by("cover_date", "store_date"),
            ),
            "characters",
            "teams",
            "universes",
        )
    )

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .annotate(
                average_rating=Avg(
                    "ratings__rating", output_field=DecimalField(max_digits=3, decimal_places=2)
                ),
                rating_count=Count("ratings", distinct=True),
            )
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        issue = context["object"]

        try:
            next_issue = issue.get_next_by_cover_date(series=issue.series)
            next_issue.series = issue.series
        except ObjectDoesNotExist:
            next_issue = None

        try:
            previous_issue = issue.get_previous_by_cover_date(series=issue.series)
            previous_issue.series = issue.series
        except ObjectDoesNotExist:
            previous_issue = None

        context["navigation"] = {
            "next_issue": next_issue,
            "previous_issue": previous_issue,
        }

        # Get counts for pagination
        credits_qs = (
            Credits.objects.filter(issue=issue)
            .select_related("creator")
            .defer(
                "modified",
                "creator__desc",
                "creator__cv_id",
                "creator__modified",
                "creator__created_on",
                "creator__birth",
                "creator__death",
                "creator__alias",
            )
            .order_by("creator__name")
            .distinct("creator__name")
            .prefetch_related(
                Prefetch("role", queryset=Role.objects.defer("order", "notes", "modified"))
            )
        )
        credits_count = credits_qs.count()
        context["credits_count"] = credits_count
        if credits_count > 0:
            context["credits"] = credits_qs[:DETAIL_PAGINATE_BY]

        # Prefetched in get_queryset(), so counting the full list costs no query.
        for relation in ("characters", "teams", "universes"):
            related = list(getattr(issue, relation).all())
            context[f"{relation}_count"] = len(related)
            context[relation] = related[:DETAIL_PAGINATE_BY]

        if self.request.user.is_authenticated:
            context["on_wish_list"] = WishListItem.objects.filter(
                wish_list__user=self.request.user,
                issue=issue,
            ).exists()
            context["user_rating"] = IssueRating.objects.filter(
                issue=issue,
                user=self.request.user,
            ).first()

        # The shortcuts save at once, so they aren't offered when the change would be held.
        direct_edits = False
        if self.request.user.is_authenticated:
            # Shown in place of the Edit button; looked up once for both.
            user_permissions = permissions.for_request(self.request)
            context["held_change"] = held_change = held.pending_change_for(user_permissions, issue)
            direct_edits = (
                held.direct_edit_refusal(user_permissions, issue, pending=held_change) is None
            )
        context["show_duplicate_credits"] = direct_edits and supports_credit_duplication(issue)
        context["show_reprint_sync"] = direct_edits and supports_reprint_sync(issue)
        context["can_rate"] = self.request.user.is_authenticated and issue.is_released
        context["average_rating"] = issue.average_rating
        context["rating_count"] = issue.rating_count

        return context


class IssueDetailRedirect(SlugRedirectView):
    model = Issue
    url_name = "issue:detail"


class SearchIssueList(IssueList):
    """
    Legacy search view for backward compatibility with existing bookmarks/links.
    The main IssueList view now handles all filtering.
    """


class IssueFormsetsMixin(FormsetEditMixin):
    """The issue form's credits, variants and attribution formsets."""

    def get_formsets(self, data=None, files=None):
        issue = self.object
        formsets = {
            "credits": CreditsFormSet(
                data,
                instance=issue,
                queryset=(
                    Credits.objects.filter(issue=issue).prefetch_related("role") if issue else None
                ),
                prefix="credits",
            ),
            "variants": VariantFormset(
                data,
                files,
                instance=issue,
                queryset=Variant.objects.filter(issue=issue) if issue else None,
                prefix="variants",
            ),
            "attribution": AttributionFormSet(
                data,
                instance=issue,
                queryset=Attribution.objects.filter(issues=issue) if issue else None,
                prefix="attribution",
            ),
        }
        if issue and data is not None:
            for formset in formsets.values():
                formset.full_clean()
        return formsets

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["minimum_year"] = MINIMUM_YEAR
        # Formsets passed in (already validated by form_valid) are kept so their errors show.
        if "credits" not in context:
            context.update(self.get_formsets(self.request.POST or None, self.request.FILES or None))
        return context


class IssueCreate(ModerationMixin, IssueFormsetsMixin, LoginRequiredMixin, CreateView):
    model = Issue
    form_class = IssueForm
    creates_object = True

    def formsets_valid(self, form, formsets):
        # Validate against the unsaved issue so variant UPCs are checked against its cover date.
        formsets["variants"].instance = form.instance
        return super().formsets_valid(form, formsets)

    def form_valid(self, form):
        formsets = self.get_formsets(self.request.POST, self.request.FILES)
        if not self.formsets_valid(form, formsets):
            return self.render_to_response(self.get_context_data(form=form, **formsets))
        try:
            with transaction.atomic():
                self.save_forms(form, formsets, self.request.user)
                LOGGER.info(
                    "Issue: %s #%s was created by %s",
                    form.instance.series,
                    form.instance.number,
                    self.request.user,
                )
        except IntegrityError:
            # The save was rolled back, so don't bind the re-rendered formsets to it.
            self.object = None
            form.add_error(
                None,
                "An issue with this series and number already exists. "
                "It may have been created by another user.",
            )
            return self.form_invalid(form)
        # Not super().form_valid(): it would call form.save() a second time.
        return HttpResponseRedirect(self.get_success_url())


class IssueUpdate(ModerationMixin, IssueFormsetsMixin, LoginRequiredMixin, UpdateView):
    model = Issue
    form_class = IssueForm

    def form_valid(self, form):
        formsets = self.get_formsets(self.request.POST, self.request.FILES)
        with transaction.atomic():
            if not self.formsets_valid(form, formsets):
                return super().form_invalid(form)
            self.save_forms(form, formsets, self.request.user)
            LOGGER.info(
                "Issue: %s #%s was updated by %s",
                form.instance.series,
                form.instance.number,
                self.request.user,
            )
        # Not super().form_valid(): it would call form.save() a second time, outside the
        # transaction.
        return HttpResponseRedirect(self.get_success_url())


class IssueFormsetAddRowView(LoginRequiredMixin, View):
    """Base view for adding new formset rows via HTMX."""

    formset_class = None
    template_name = None
    prefix = None

    def get(self, request):
        """Return a new empty form row."""
        # Get the form index from the request
        form_idx = int(request.GET.get("form_idx", 0))

        # Create a formset with one empty form
        formset = self.formset_class(prefix=self.prefix)

        # Get the empty form and set its index
        form = formset.empty_form
        form_html = render_to_string(
            self.template_name,
            {
                "form": form,
                "form_idx": form_idx,
                "prefix": self.prefix,
            },
        )

        # Replace __prefix__ placeholder with the actual form index
        form_html = form_html.replace(f"{self.prefix}-__prefix__", f"{self.prefix}-{form_idx}")

        return HttpResponse(form_html)


class IssueCreditsAddRowView(IssueFormsetAddRowView):
    """HTMX endpoint for adding a new credit form row."""

    formset_class = CreditsFormSet
    template_name = "comicsdb/partials/credits_formset_row.html"
    prefix = "credits"


class IssueVariantsAddRowView(IssueFormsetAddRowView):
    """HTMX endpoint for adding a new variant form row."""

    formset_class = VariantFormset
    template_name = "comicsdb/partials/variants_formset_row.html"
    prefix = "variants"


class IssueAttributionAddRowView(IssueFormsetAddRowView):
    """HTMX endpoint for adding a new attribution form row."""

    formset_class = AttributionFormSet
    template_name = "comicsdb/partials/attribution_formset_row.html"
    prefix = "attribution"


def _duplicate_credits_result(copied: int, skipped: int, previous_issue: Issue):
    """Return ``(message_level, message)`` describing what was duplicated."""
    if copied and skipped:
        return messages.SUCCESS, _(
            "Successfully duplicated %(credits)s credit(s) from %(issue)s."
            " Skipped %(skipped)s variant cover credit(s)."
        ) % {"credits": copied, "issue": previous_issue, "skipped": skipped}
    if copied:
        return messages.SUCCESS, _(
            "Successfully duplicated %(credits)s credit(s) from %(issue)s."
        ) % {"credits": copied, "issue": previous_issue}
    if skipped:
        return messages.INFO, _(
            "No credits were duplicated. Skipped %(skipped)s variant cover credit(s)"
            " from %(issue)s."
        ) % {"skipped": skipped, "issue": previous_issue}
    return messages.INFO, _("No credits found in %(issue)s to duplicate.") % {
        "issue": previous_issue
    }


class IssueDuplicateCreditsView(LoginRequiredMixin, View):
    """
    View to duplicate credits from the previous issue in the same series.
    """

    def post(self, request, slug):
        """
        Copy all credits (creators and their roles) from the previous issue
        to the current issue. Only works if the current issue has no existing credits.

        Args:
            request: HTTP request object
            slug: Issue slug identifier

        Returns:
            HttpResponseRedirect to the issue detail page
        """
        redirect = HttpResponseRedirect(reverse("issue:detail", args=[slug]))
        issue = get_object_or_404(
            Issue.objects.select_related("series", "series__publisher"), slug=slug
        )
        if refusal := held.direct_edit_refusal(permissions.for_request(request), issue):
            messages.warning(request, refusal)
            return redirect

        try:
            previous_issue, previous_credits = credit_duplication_source(issue)
        except CreditDuplicationBlockedError as blocked:
            messages.add_message(request, blocked.level, blocked.message)
            return redirect

        to_copy, skipped = split_variant_cover_credits(previous_credits, issue)
        copy_credits(
            issue,
            to_copy,
            request.user,
            change_reason=f"Copied from {previous_issue}",
        )
        LOGGER.info(
            "Duplicated %d credit(s) from %s to %s by %s (skipped %d cover credit(s))",
            len(to_copy),
            previous_issue,
            issue,
            request.user,
            len(skipped),
        )

        level, message = _duplicate_credits_result(len(to_copy), len(skipped), previous_issue)
        messages.add_message(request, level, message)
        return redirect


# How many skipped reprint names to list in the warning before truncating.
MAX_SKIPPED_REPRINT_NAMES = 3


def _reprint_sync_summary(content: ReprintContent) -> str:
    """Return e.g. "3 character(s), 1 team(s) and 2 story title(s)"."""
    parts = []
    if content.characters:
        parts.append(_("%(count)s character(s)") % {"count": len(content.characters)})
    if content.teams:
        parts.append(_("%(count)s team(s)") % {"count": len(content.teams)})
    if content.stories:
        parts.append(_("%(count)s story title(s)") % {"count": len(content.stories)})

    if len(parts) > 1:
        return _("%(first)s and %(last)s") % {"first": ", ".join(parts[:-1]), "last": parts[-1]}
    return parts[0]


class IssueReprintSyncView(LoginRequiredMixin, View):
    """
    View to synchronize characters and teams from reprinted issues
    to the current issue.
    """

    def post(self, request, slug):
        """
        Add characters, teams, and story titles from all reprinted issues to the current issue.
        Only works for Trade Paperback, Omnibus, and Hardcover series types.
        Only syncs issues with one story title or less.
        Only syncs if the issue has no existing characters, teams, or stories.

        For story titles: If a reprinted issue has a story title, it's added.
        If no story title exists, "[Untitled]" is added instead.

        Args:
            request: HTTP request object
            slug: Issue slug identifier

        Returns:
            HttpResponseRedirect to the issue detail page
        """
        redirect = HttpResponseRedirect(reverse("issue:detail", args=[slug]))
        issue = get_object_or_404(
            Issue.objects.select_related("series", "series__series_type").prefetch_related(
                "reprints", "reprints__characters", "reprints__teams", "characters", "teams"
            ),
            slug=slug,
        )
        if refusal := held.direct_edit_refusal(permissions.for_request(request), issue):
            messages.warning(request, refusal)
            return redirect

        if blocker := reprint_sync_blocker(issue):
            level, message = blocker
            messages.add_message(request, level, message)
            return redirect

        content = collect_reprint_content(issue)

        if skipped := content.skipped_reprints:
            reprint_names = ", ".join(skipped[:MAX_SKIPPED_REPRINT_NAMES])
            if len(skipped) > MAX_SKIPPED_REPRINT_NAMES:
                reprint_names += "..."
            messages.warning(
                request,
                _("Skipped %(count)s reprinted issue(s) with multiple story titles: %(names)s")
                % {"count": len(skipped), "names": reprint_names},
            )

        if not content.characters and not content.teams:
            messages.info(request, _("No characters or teams found in the reprinted issues."))
            return redirect

        apply_reprint_content(issue, content, request.user)

        messages.success(
            request,
            _("Successfully added %(parts)s from reprinted issues.")
            % {"parts": _reprint_sync_summary(content)},
        )
        return redirect


class IssueDelete(PermissionRequiredMixin, DeleteView):
    model = Issue
    template_name = "comicsdb/confirm_delete.html"
    permission_required = "comicsdb.delete_issue"
    success_url = reverse_lazy("issue:list")


class IssueHistory(HistoryListView):
    model = Issue
    related_histories = [
        (Variant, "issue", "name"),
        (Credits, "issue", "creator"),
        ATTRIBUTION_HISTORY,
    ]


class _ReleaseWeekListBase(FilterableIssueListMixin, ListView):
    """Issues by store date, relative to an ISO week (Monday-Sunday).

    Subclasses set ``week_offset`` (0 = this week, 1 = next week) and ``future``.
    A non-future view lists that week's issues; a future view lists everything
    released after it.
    """

    model = Issue
    paginate_by = PAGINATE_BY
    template_name = "comicsdb/week_list.html"
    week_offset = 0
    future = False

    def get_week_start(self) -> date:
        """Return the Monday of the target ISO week."""
        return release_week_bounds(self.week_offset)[0]

    def get_queryset(self):
        week_start, week_end = release_week_bounds(self.week_offset)
        if self.future:
            queryset = Issue.objects.filter(store_date__gt=week_end)
        else:
            queryset = Issue.objects.filter(store_date__gte=week_start, store_date__lte=week_end)
        queryset = queryset.select_related("series", "series__series_type", "series__publisher")
        queryset = annotate_issue_ratings(queryset)
        filtered = IssueViewFilter(self.request.GET, queryset=queryset)
        return apply_sort(filtered.qs, self.request)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["release_day"] = self.get_week_start()
        context["future"] = self.future
        return context


class WeekList(_ReleaseWeekListBase):
    """Issues released this week."""


class NextWeekList(_ReleaseWeekListBase):
    """Issues released next week."""

    week_offset = 1


class FutureList(_ReleaseWeekListBase):
    """Issues released after next week."""

    week_offset = 1
    future = True


class IssueCreditsLoadMore(LazyLoadMixin):
    """HTMX endpoint for lazy loading more issue credits."""

    model = Issue
    relation_name = None  # Custom query with optimizations
    template_name = "comicsdb/partials/issue_credit_items.html"
    context_object_name = "credits"
    slug_context_name = "issue_slug"

    def get_queryset(self, parent_object, offset, limit):
        """Custom query with select_related, defer, and prefetch optimizations."""
        credits_qs = (
            Credits.objects.filter(issue=parent_object)
            .select_related("creator")
            .defer(
                "modified",
                "creator__desc",
                "creator__cv_id",
                "creator__modified",
                "creator__created_on",
                "creator__birth",
                "creator__death",
                "creator__alias",
            )
            .order_by("creator__name")
            .distinct("creator__name")
            .prefetch_related(
                Prefetch("role", queryset=Role.objects.defer("order", "notes", "modified"))
            )
        )
        return credits_qs[offset : offset + limit]

    def get_total_count(self, parent_object):
        """Get total count of credits."""
        return (
            Credits.objects.filter(issue=parent_object)
            .order_by("creator__name")
            .distinct("creator__name")
            .count()
        )


class IssueCharactersLoadMore(LazyLoadMixin):
    """HTMX endpoint for lazy loading more issue characters."""

    model = Issue
    relation_name = "characters"
    template_name = "comicsdb/partials/issue_character_items.html"
    context_object_name = "characters"
    slug_context_name = "issue_slug"


class IssueTeamsLoadMore(LazyLoadMixin):
    """HTMX endpoint for lazy loading more issue teams."""

    model = Issue
    relation_name = "teams"
    template_name = "comicsdb/partials/issue_team_items.html"
    context_object_name = "teams"
    slug_context_name = "issue_slug"


class IssueUniversesLoadMore(LazyLoadMixin):
    """HTMX endpoint for lazy loading more issue universes."""

    model = Issue
    relation_name = "universes"
    template_name = "comicsdb/partials/issue_universe_items.html"
    context_object_name = "universes"
    slug_context_name = "issue_slug"

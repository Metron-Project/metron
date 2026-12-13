"""Views that add issues to, or remove them from, a reading list."""

import re
from decimal import Decimal
from itertools import groupby
from operator import attrgetter

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.db import transaction
from django.db.models import Case, DecimalField, When
from django.db.models.functions import Cast
from django.http import Http404, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _, ngettext
from django.views.generic import DeleteView, FormView

from comicsdb.views.issue_list_helpers import filter_issues_by_number_range
from reading_lists.forms import (
    AddIssuesFromArcForm,
    AddIssuesFromSeriesForm,
    AddIssueWithSearchForm,
)
from reading_lists.models import ReadingList, ReadingListItem
from reading_lists.services import (
    MissingIssuesError,
    add_issues_to_reading_list,
    issues_must_exist,
    lock_reading_list,
    remove_reading_list_item,
)
from reading_lists.views.mixins import ManageReadingListMixin

ISSUE_NUMBER_PATTERN = r"^-?[0-9]+(\.[0-9]+)?$"
NUMERIC_ISSUE_NUMBER = Case(
    When(number__regex=ISSUE_NUMBER_PATTERN, then=Cast("number", DecimalField()))
)


def issues_in_publication_order(issues, start=None, end=None):
    issues = issues.annotate(numeric_number=NUMERIC_ISSUE_NUMBER).order_by(
        "cover_date", "numeric_number", "number", "pk"
    )
    if start or end:
        issues = issues_in_range(issues, start, end)

    ordered = []
    for _cover_date, issues_on_date in groupby(issues, key=attrgetter("cover_date")):
        # Keep undated issues in their number positions and sort the rest by release.
        group = list(issues_on_date)
        dated = sorted((issue for issue in group if issue.store_date), key=attrgetter("store_date"))
        releases = iter(dated)
        ordered.extend(next(releases) if issue.store_date else issue for issue in group)
    return ordered


def issues_in_range(issues, start, end):
    if any(bound and not re.fullmatch(ISSUE_NUMBER_PATTERN, bound) for bound in (start, end)):
        return filter_issues_by_number_range(issues, start, end)

    lower = Decimal(start) if start else Decimal("-Infinity")
    upper = Decimal(end) if end else Decimal("Infinity")
    selected = []
    first = last = None
    for issue in issues:
        if issue.numeric_number is None:
            selected.append(issue)
            continue
        if not lower <= issue.numeric_number <= upper:
            continue
        if first is None:
            first = len(selected)
        selected.append(issue)
        last = len(selected)

    if first is None:
        return []
    # Keep labels between matching issues and through either open end.
    return selected[first if start else None : last if end else None]


def missing_issues_response(view, form):
    """Show the form again, explaining that some of its issues were just deleted."""
    form.add_error(
        None,
        _("Some of these issues were deleted while you were adding them. Please try again."),
    )
    return view.form_invalid(form)


class RemoveIssueFromReadingListView(
    ManageReadingListMixin, LoginRequiredMixin, UserPassesTestMixin, DeleteView
):
    """Remove an issue from a reading list."""

    model = ReadingListItem
    template_name = "reading_lists/remove_issue_confirm.html"

    def get_object(self):
        return get_object_or_404(
            ReadingListItem,
            reading_list=self.reading_list,
            pk=self.kwargs["item_pk"],
        )

    def form_valid(self, form):
        """Remove the item and renumber the rest of the list 1..n."""
        with transaction.atomic():
            if not lock_reading_list(self.reading_list):
                # The list was deleted meanwhile: there's nothing to report or
                # redirect back to.
                raise Http404
            # Load the item again under the lock, in case another request removed it.
            self.object = get_object_or_404(
                ReadingListItem, reading_list=self.reading_list, pk=self.object.pk
            )
            remove_reading_list_item(self.object)
        return HttpResponseRedirect(self.get_success_url())

    def get_success_url(self):
        messages.success(
            self.request,
            _("Removed %(issue)s from '%(name)s'!")
            % {"issue": self.object.issue, "name": self.reading_list.name},
        )
        return reverse("reading-list:detail", kwargs={"slug": self.reading_list.slug})


class AddIssueWithAutocompleteView(
    ManageReadingListMixin, LoginRequiredMixin, UserPassesTestMixin, FormView
):
    """Add an issue to a reading list using autocomplete search."""

    form_class = AddIssueWithSearchForm
    template_name = "reading_lists/add_issue_autocomplete.html"

    def form_valid(self, form):
        new_issues = list(form.cleaned_data["issues"])
        # Already parsed into de-duplicated ints by the form (existing + new issue pks).
        issue_order = form.cleaned_data["issue_order"]

        # Read and write the items under the list's lock, so a concurrent change
        # (e.g. through the API) can't interleave with this reordering.
        try:
            with transaction.atomic():
                if not lock_reading_list(self.reading_list):
                    raise Http404
                added_issues, reordered_count = self._apply_order(new_issues, issue_order)
        except MissingIssuesError:
            return missing_issues_response(self, form)
        self._report_changes(added_issues, reordered_count)
        return redirect(self.get_success_url())

    def _apply_order(self, new_issues, issue_order):
        """Add ``new_issues`` and order the list by ``issue_order`` (issue pks).

        Returns the added issues' names and the number of existing items moved.
        """
        # One query each for the list's items and the new issues, instead of per entry.
        items_by_issue = {
            item.issue_id: item for item in self.reading_list.reading_list_items.all()
        }
        new_issues_by_pk = {issue.pk: issue for issue in new_issues}
        if not issue_order:
            # Default to existing issues (in their current order) + new issues.
            existing = sorted(items_by_issue.values(), key=lambda item: item.order)
            issue_order = [item.issue_id for item in existing] + list(new_issues_by_pk)

        items_to_update = []
        items_to_create = []
        added_issues = []
        placed = set()
        new_order = 0
        for issue_pk in issue_order:
            if item := items_by_issue.get(issue_pk):
                new_order += 1
                placed.add(issue_pk)
                if item.order != new_order:
                    item.order = new_order
                    items_to_update.append(item)
            elif issue := new_issues_by_pk.get(issue_pk):
                new_order += 1
                items_to_create.append(
                    ReadingListItem(reading_list=self.reading_list, issue=issue, order=new_order)
                )
                added_issues.append(str(issue))
            # Any other pk (not on the list and not being added) is ignored.

        # Items missing from issue_order (e.g. added through the API after this
        # form was loaded) go after the ordered ones, so no two share an order.
        unplaced = sorted(
            (item for pk, item in items_by_issue.items() if pk not in placed),
            key=lambda item: (item.order, item.pk),
        )
        for item in unplaced:
            new_order += 1
            if item.order != new_order:
                item.order = new_order
                items_to_update.append(item)

        # Counted after the unplaced items, since moving them is a change too.
        reordered_count = len(items_to_update)

        ReadingListItem.objects.bulk_update(items_to_update, ["order"])
        with issues_must_exist([item.issue_id for item in items_to_create]):
            ReadingListItem.objects.bulk_create(items_to_create)
        if items_to_update or items_to_create:
            # Bulk writes skip the post_save signal that normally bumps this.
            ReadingList.objects.filter(pk=self.reading_list.pk).update(modified=timezone.now())
        return added_issues, reordered_count

    def _report_changes(self, added_issues, reordered_count):
        added_count = len(added_issues)
        # Provide feedback
        message_parts = []
        if added_count > 0:
            if added_count == 1:
                message_parts.append(_("Added %(issue)s") % {"issue": added_issues[0]})
            else:
                message_parts.append(
                    ngettext("Added %(count)d issue", "Added %(count)d issues", added_count)
                    % {"count": added_count}
                )

        if reordered_count > 0:
            message_parts.append(
                ngettext(
                    "reordered %(count)d existing issue",
                    "reordered %(count)d existing issues",
                    reordered_count,
                )
                % {"count": reordered_count}
            )

        if message_parts:
            if len(message_parts) > 1:
                summary = _("%(first)s and %(second)s") % {
                    "first": message_parts[0],
                    "second": message_parts[1],
                }
            else:
                summary = message_parts[0]
            messages.success(
                self.request,
                _("%(summary)s in '%(name)s'!")
                % {"summary": summary, "name": self.reading_list.name},
            )

        if added_count == 0 and reordered_count == 0:
            messages.info(self.request, _("No changes were made."))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Get existing issues in the reading list
        context["existing_items"] = self.reading_list.reading_list_items.select_related(
            "issue__series__series_type"
        ).order_by("order")
        return context


class AddIssuesFromSeriesView(
    ManageReadingListMixin, LoginRequiredMixin, UserPassesTestMixin, FormView
):
    """Add multiple issues from a series to a reading list."""

    form_class = AddIssuesFromSeriesForm
    template_name = "reading_lists/add_issues_from_series.html"

    def form_valid(self, form):
        series = form.cleaned_data["series"]
        range_type = form.cleaned_data["range_type"]
        start_number = form.cleaned_data.get("start_number")
        end_number = form.cleaned_data.get("end_number")
        position = form.cleaned_data["position"]

        if range_type == "range":
            issues_to_add = issues_in_publication_order(series.issues, start_number, end_number)
        else:
            issues_to_add = issues_in_publication_order(series.issues)

        try:
            added_count = add_issues_to_reading_list(self.reading_list, issues_to_add, position)
        except MissingIssuesError:
            return missing_issues_response(self, form)

        if added_count == 0:
            messages.info(
                self.request,
                _("No new issues to add. All issues from %(series)s are already in the list.")
                % {"series": series},
            )
            return redirect(self.get_success_url())

        if position == "beginning":
            message = ngettext(
                "Added %(count)d issue from %(series)s at the beginning of '%(name)s'!",
                "Added %(count)d issues from %(series)s at the beginning of '%(name)s'!",
                added_count,
            )
        else:
            message = ngettext(
                "Added %(count)d issue from %(series)s at the end of '%(name)s'!",
                "Added %(count)d issues from %(series)s at the end of '%(name)s'!",
                added_count,
            )
        messages.success(
            self.request,
            message % {"count": added_count, "series": series, "name": self.reading_list.name},
        )

        return redirect(self.get_success_url())


class AddIssuesFromArcView(
    ManageReadingListMixin, LoginRequiredMixin, UserPassesTestMixin, FormView
):
    """Add all issues from a story arc to a reading list."""

    form_class = AddIssuesFromArcForm
    template_name = "reading_lists/add_issues_from_arc.html"

    def form_valid(self, form):
        arc = form.cleaned_data["arc"]
        position = form.cleaned_data["position"]

        issues_to_add = issues_in_publication_order(arc.issues)
        try:
            added_count = add_issues_to_reading_list(self.reading_list, issues_to_add, position)
        except MissingIssuesError:
            return missing_issues_response(self, form)

        if added_count == 0:
            messages.info(
                self.request,
                _("No new issues to add. All issues from %(arc)s are already in the list.")
                % {"arc": arc},
            )
            return redirect(self.get_success_url())

        if position == "beginning":
            message = ngettext(
                "Added %(count)d issue from %(arc)s at the beginning of '%(name)s'!",
                "Added %(count)d issues from %(arc)s at the beginning of '%(name)s'!",
                added_count,
            )
        else:
            message = ngettext(
                "Added %(count)d issue from %(arc)s at the end of '%(name)s'!",
                "Added %(count)d issues from %(arc)s at the end of '%(name)s'!",
                added_count,
            )
        messages.success(
            self.request,
            message % {"count": added_count, "arc": arc, "name": self.reading_list.name},
        )

        return redirect(self.get_success_url())

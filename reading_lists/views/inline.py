"""HTMX endpoints for in-place rating and issue-type edits."""

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Avg, Count
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_POST

from comicsdb.views.ratings import apply_rating_update
from reading_lists.models import ReadingList, ReadingListItem, ReadingListRating
from reading_lists.services import can_manage_reading_list, lock_reading_list


def _items_for_display():
    """Reading list items with what the item partials show (issue, series, publisher)."""
    return ReadingListItem.objects.select_related(
        "issue__series__series_type", "issue__series__publisher"
    )


@login_required
@require_POST
def update_reading_list_rating(request, slug):
    """HTMX view to update the rating of a reading list."""
    reading_list = get_object_or_404(ReadingList, slug=slug)

    # Only allow rating public lists
    if reading_list.is_private:
        return HttpResponseForbidden("Cannot rate private reading lists")

    # Prevent users from rating their own reading lists
    if reading_list.user_id == request.user.pk:
        return HttpResponseForbidden("Cannot rate your own reading list")

    apply_rating_update(
        ReadingListRating,
        {"reading_list": reading_list, "user": request.user},
        request.POST.get("rating"),
    )

    # Get user's current rating and average
    user_rating = ReadingListRating.objects.filter(
        reading_list=reading_list,
        user=request.user,
    ).first()

    # Calculate average rating
    avg_data = reading_list.ratings.aggregate(
        avg=Avg("rating"),
        count=Count("id"),
    )

    # Return the updated rating partial
    return render(
        request,
        "partials/rating_widget.html",
        {
            "rated_object": reading_list,
            "rate_url_name": "reading-list:rate",
            "rate_url_arg": reading_list.slug,
            "user_rating": user_rating,
            "average_rating": avg_data["avg"],
            "rating_count": avg_data["count"],
            "show_ratings": True,
            "can_rate": True,
        },
    )


def _managed_reading_list(request, slug):
    """Return the reading list named by ``slug``; 403 unless the user can manage it."""
    reading_list = get_object_or_404(ReadingList.objects.select_related("user"), slug=slug)
    if not can_manage_reading_list(request.user, reading_list):
        raise PermissionDenied
    return reading_list


def _render_item(request, slug, item, *, editing=False):
    """Render ``item`` as its row in the list, or as the row's issue-type edit form."""
    if editing:
        template_name = "reading_lists/partials/readinglist_item_edit.html"
    else:
        template_name = "reading_lists/partials/readinglist_item.html"
    return render(
        request,
        template_name,
        {"item": item, "reading_list_slug": slug, "is_owner": True},
    )


@login_required
def edit_issue_type(request, slug, item_pk):
    """HTMX view to show the edit form for issue type."""
    reading_list = _managed_reading_list(request, slug)
    item = get_object_or_404(_items_for_display(), reading_list=reading_list, pk=item_pk)
    return _render_item(request, slug, item, editing=True)


@login_required
@require_POST
def update_issue_type(request, slug, item_pk):
    """HTMX view to update the issue type of a reading list item."""
    reading_list = _managed_reading_list(request, slug)
    issue_type = request.POST.get("issue_type", "")
    with transaction.atomic():
        # Load the item under the list lock and save only its issue type: a full
        # save of a stale item would write back an old order after a move, or
        # re-insert an item that was just removed.
        if not lock_reading_list(reading_list):
            raise Http404
        item = get_object_or_404(_items_for_display(), reading_list=reading_list, pk=item_pk)
        if issue_type in ReadingListItem.IssueType.values or issue_type == "":
            item.issue_type = issue_type
            item.save(update_fields=["issue_type"])
    return _render_item(request, slug, item)


@login_required
def cancel_edit_issue_type(request, slug, item_pk):
    """HTMX view to cancel editing and return to display mode."""
    reading_list = _managed_reading_list(request, slug)
    item = get_object_or_404(_items_for_display(), reading_list=reading_list, pk=item_pk)
    return _render_item(request, slug, item)

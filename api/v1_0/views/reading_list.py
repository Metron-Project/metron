from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.settings import api_settings

from api.v1_0.serializers import (
    ReadingListAddItemsResponseSerializer,
    ReadingListAddItemsSerializer,
    ReadingListBulkUpdateResponseSerializer,
    ReadingListItemIssueTypeSerializer,
    ReadingListItemSerializer,
    ReadingListItemUpdateSerializer,
    ReadingListListSerializer,
    ReadingListReadSerializer,
    ReadingListRemoveItemsResponseSerializer,
    ReadingListRemoveItemsSerializer,
    ReadingListSetOrderSerializer,
    ReadingListWriteSerializer,
)
from api.v1_0.serializers.reading_list import (
    item_set_mismatch_messages,
    missing_issues_message,
    unknown_items_message,
)
from api.v1_0.views.mixins import ActionSerializerMixin, ConditionalRetrieveModelMixin
from comicsdb.filters.reading_list import ReadingListFilter
from reading_lists.forms import MAX_ISSUE_ORDER_LENGTH
from reading_lists.models import ReadingList, ReadingListItem
from reading_lists.services import (
    ItemSetMismatchError,
    MissingIssuesError,
    UnknownItemsError,
    add_issues_to_reading_list,
    can_manage_reading_list,
    lock_reading_list,
    move_reading_list_item,
    remove_reading_list_item,
    remove_reading_list_items,
    set_reading_list_item_issue_types,
    set_reading_list_order,
)

# How many times a create is tried when the INSERT loses a race for its slug.
SAVE_ATTEMPTS = 3

ITEM_PK_PARAMETER = OpenApiParameter(name="item_pk", type=int, location="path", required=True)


class ReadingListItemsPagination(PageNumberPagination):
    """Custom pagination for reading list items with 50 items per page."""

    page_size = 50


class CanManageReadingList(permissions.BasePermission):
    """Allow writes only to users who can manage the list on the site.

    Reads stay governed by the viewset's queryset (public lists plus your own).
    """

    def has_object_permission(self, request, view, obj):
        if request.method in permissions.SAFE_METHODS:
            return True
        return can_manage_reading_list(request.user, obj)


class ReadingListViewSet(
    ActionSerializerMixin,
    ConditionalRetrieveModelMixin,
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """
    list:
    Returns a list of reading lists based on user permissions.
    Requires authentication.
    - Authenticated users: Public lists + own lists
    - Admin users and 'reading list editor' members: Public lists + own lists + Metron's lists

    retrieve:
    Returns the information of an individual reading list.
    Requires authentication.

    create:
    Creates a reading list owned by the authenticated user.
    Only staff can set `attribution_source` and `attribution_url`.

    update:
    Edits a reading list. Requires permission to manage the list.

    partial_update:
    Edits some fields of a reading list. Requires permission to manage the list.

    destroy:
    Deletes a reading list. Requires permission to manage the list.
    """

    # Not cache-enabled (no cache_model_label), so get_object() always runs and
    # CanManageReadingList's object-level check is always applied.
    permission_classes = [permissions.IsAuthenticated, CanManageReadingList]
    queryset = ReadingList.objects.all()
    filterset_class = ReadingListFilter
    pagination_class = ReadingListItemsPagination
    serializer_class = ReadingListReadSerializer
    serializer_classes = {
        "list": ReadingListListSerializer,
        "items": ReadingListItemSerializer,
        "create": ReadingListWriteSerializer,
        "update": ReadingListWriteSerializer,
        "partial_update": ReadingListWriteSerializer,
    }

    def get_queryset(self):
        """Filter reading lists based on user permissions and visibility rules."""
        queryset = (
            ReadingList.objects.select_related("user", "previous", "next")
            .with_rating_stats()
            .order_by("name", "attribution_source", "user")
        )

        # The same rule as the site: public lists and your own, plus the Metron
        # account's lists for staff and 'reading list editor' members. Writes use
        # it too; CanManageReadingList then decides whether a write is allowed.
        return queryset.visible_to(self.request.user)

    @staticmethod
    def _lock_reading_list(reading_list):
        """Lock the list's row (see lock_reading_list); 404 if it was just deleted."""
        if not lock_reading_list(reading_list):
            raise Http404

    def _lock_for_write(self, reading_list):
        """Lock the list, re-read it and check permission again, before a write.

        get_object() checked permission before the lock, but the list may have
        changed owner since (or the user lost editor rights), so the write must
        be allowed against the list as it is under the lock. Re-reading also
        keeps a save from writing back fields another request just changed.
        Must be called inside a transaction; raises 404 or 403.
        """
        self._lock_reading_list(reading_list)
        reading_list.refresh_from_db()
        self.check_object_permissions(self.request, reading_list)

    @staticmethod
    def _save(serializer, **kwargs):
        """Save ``serializer``, recovering from races with concurrent requests.

        - Another request may have taken the name after validation ran; if so,
          validate() now raises the usual 400.
        - Otherwise a create most likely lost a race for its slug, which
          pre_save_slug picks by reading the slugs in use. A failed create leaves
          serializer.instance unset, so trying again generates a fresh slug.

        Any other integrity error, or one that persists, is raised.
        """
        creating = serializer.instance is None
        for attempt in range(1, SAVE_ATTEMPTS + 1):
            try:
                with transaction.atomic():
                    return serializer.save(**kwargs)
            except IntegrityError:
                serializer.validate(serializer.validated_data)
                if not creating or attempt == SAVE_ATTEMPTS:
                    raise
        return None  # pragma: no cover - the loop always returns or raises

    def filter_queryset(self, queryset):
        # The filters are for searching the list endpoint. Applied to a detail or
        # write request, a query string like ?is_private=false would turn a list
        # the user can see into a 404.
        if self.action != "list":
            return queryset
        return super().filter_queryset(queryset)

    def _read_response(self, reading_list, status_code):
        """Respond with the full detail representation of ``reading_list``."""
        # Re-read through get_queryset() for the rating annotations the read
        # serializer expects. A list deleted by another request since the write
        # committed is a 404, not a 500.
        try:
            instance = self.get_queryset().get(pk=reading_list.pk)
        except ReadingList.DoesNotExist:
            raise Http404 from None
        serializer = ReadingListReadSerializer(instance, context=self.get_serializer_context())
        return Response(serializer.data, status=status_code)

    @extend_schema(request=ReadingListWriteSerializer, responses={201: ReadingListReadSerializer})
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        reading_list = self._save(serializer, user=request.user)
        return self._read_response(reading_list, status.HTTP_201_CREATED)

    @extend_schema(request=ReadingListWriteSerializer, responses={200: ReadingListReadSerializer})
    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        with transaction.atomic():
            # Without the lock, a save racing a DELETE finds no row to UPDATE and
            # Django falls back to an INSERT, bringing the deleted list back.
            self._lock_for_write(instance)
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            serializer.is_valid(raise_exception=True)
            reading_list = self._save(serializer)
            return self._read_response(reading_list, status.HTTP_200_OK)

    @extend_schema(request=ReadingListWriteSerializer, responses={200: ReadingListReadSerializer})
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    def perform_destroy(self, instance):
        # Lock the list first, as the item writes do: deleting it removes its
        # items before the list row, so without the lock a concurrent item write
        # (list row, then item rows) takes the same rows in the opposite order
        # and the two can deadlock.
        with transaction.atomic():
            self._lock_for_write(instance)
            instance.delete()

    @extend_schema(
        responses={200: ReadingListItemSerializer(many=True)},
        filters=False,
    )
    @action(detail=True)
    def items(self, request, pk=None):
        """Returns a paginated list of items for this reading list."""
        reading_list = self.get_object()
        queryset = reading_list.reading_list_items.select_related(
            "issue__series", "issue__series__series_type"
        ).order_by("order")
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = ReadingListItemSerializer(page, many=True, context={"request": request})
            return self.get_paginated_response(serializer.data)
        raise Http404

    @extend_schema(
        request=ReadingListAddItemsSerializer,
        responses={
            201: ReadingListAddItemsResponseSerializer,
            200: ReadingListAddItemsResponseSerializer,
        },
        filters=False,
    )
    @action(detail=True, methods=["post"], url_path="items/add")
    def add_items(self, request, pk=None):
        """Add issues to this reading list, in the order given.

        Issues already on the list are skipped. `position` is `end` (the default)
        to append the issues, or `beginning` to insert them before the existing ones.
        """
        reading_list = self.get_object()
        serializer = ReadingListAddItemsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        # Validation already turned the ids into Issue objects, in the order given.
        issues = serializer.validated_data["issue_ids"]
        issue_ids = [issue.pk for issue in issues]
        position = serializer.validated_data["position"]

        with transaction.atomic():
            self._lock_for_write(reading_list)
            existing_ids = set(
                reading_list.reading_list_items.filter(issue_id__in=issue_ids).values_list(
                    "issue_id", flat=True
                )
            )
            added_count = self._add_issues(reading_list, issues, position)
            # Read the new items while the lock is held, so a concurrent move or
            # removal can't make them disagree with added_count.
            added_items = list(
                reading_list.reading_list_items.filter(issue_id__in=issue_ids)
                .exclude(issue_id__in=existing_ids)
                .select_related("issue__series", "issue__series__series_type")
                .order_by("order")
            )
        data = {
            "added_count": added_count,
            "skipped_issue_ids": [pk for pk in issue_ids if pk in existing_ids],
            "items": ReadingListItemSerializer(
                added_items, many=True, context={"request": request}
            ).data,
        }
        return Response(data, status=status.HTTP_201_CREATED if added_count else status.HTTP_200_OK)

    @staticmethod
    def _add_issues(reading_list, issues, position):
        """Add ``issues``, turning one deleted since validation into a 400."""
        try:
            return add_issues_to_reading_list(reading_list, issues, position)
        except MissingIssuesError as error:
            raise ValidationError(
                {"issue_ids": [missing_issues_message(error.issue_ids)]}
            ) from None

    @extend_schema(
        request=ReadingListItemUpdateSerializer,
        responses={200: ReadingListItemSerializer},
        parameters=[ITEM_PK_PARAMETER],
        filters=False,
    )
    @action(detail=True, methods=["patch"], url_path=r"items/(?P<item_pk>\d+)/update")
    def update_item(self, request, pk=None, item_pk=None):
        """Move an item to a new position and/or change its issue type.

        `order` is the item's new 1-based position; the rest of the list is
        renumbered around it, and a position past the end moves it to the end.
        """
        reading_list = self.get_object()
        serializer = ReadingListItemUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        with transaction.atomic():
            self._lock_for_write(reading_list)
            item = get_object_or_404(ReadingListItem, pk=item_pk, reading_list=reading_list)
            item.reading_list = reading_list  # already loaded; saves a query
            if "issue_type" in data and data["issue_type"] != item.issue_type:
                item.issue_type = data["issue_type"]
                item.save(update_fields=["issue_type"])
            if "order" in data:
                move_reading_list_item(item, data["order"])
            # Read the result while the lock is held, so a removal right after
            # this commits can't turn a successful move into a 500.
            item = ReadingListItem.objects.select_related(
                "issue__series", "issue__series__series_type"
            ).get(pk=item.pk)
        return Response(ReadingListItemSerializer(item, context={"request": request}).data)

    @extend_schema(responses={204: None, 404: None}, parameters=[ITEM_PK_PARAMETER], filters=False)
    @action(detail=True, methods=["delete"], url_path=r"items/(?P<item_pk>\d+)/remove")
    def remove_item(self, request, pk=None, item_pk=None):
        """Remove an item from this reading list.

        The remaining items are renumbered 1..n, so `order` stays a position.
        """
        reading_list = self.get_object()
        with transaction.atomic():
            self._lock_for_write(reading_list)
            item = get_object_or_404(ReadingListItem, pk=item_pk, reading_list=reading_list)
            remove_reading_list_item(item)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(request=ReadingListSetOrderSerializer, responses={204: None}, filters=False)
    @action(detail=True, methods=["put"], url_path="items/order")
    def set_order(self, request, pk=None):
        """Put every item of this reading list in a new order, in one request.

        `item_ids` must list every item of the list exactly once, in the new
        reading order; they are renumbered 1..n. Ids not on the list, missing
        items or repeated ids are a 400 naming them, and nothing changes, so an
        order built from an out-of-date read of the list is refused. Takes up to
        5000 ids, or as many as the list has items if that's more.
        """
        reading_list = self.get_object()
        # Sizes the id cap (see ReadingListSetOrderSerializer). Counted before the
        # lock, but it only bounds the payload: the exact check runs under the lock.
        item_count = reading_list.reading_list_items.count()
        serializer = ReadingListSetOrderSerializer(
            data=request.data, context={"item_count": item_count}
        )
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            self._lock_for_write(reading_list)
            try:
                set_reading_list_order(reading_list, serializer.validated_data["item_ids"])
            except ItemSetMismatchError as error:
                raise ValidationError(
                    {"item_ids": item_set_mismatch_messages(error.unknown, error.missing)}
                ) from None
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        # The default would collide with the per-item update's, and the suffix
        # added to resolve it could rename that existing operation.
        operation_id="api_reading_list_items_bulk_update_partial_update",
        request=ReadingListItemIssueTypeSerializer(many=True),
        responses={200: ReadingListBulkUpdateResponseSerializer},
        filters=False,
    )
    @action(detail=True, methods=["patch"], url_path="items/update")
    def update_items(self, request, pk=None):
        """Change the issue type of several items of this reading list at once.

        All or nothing: if any entry is invalid, or names an item that isn't on
        this list, the request is a 400 and nothing changes. To reorder items,
        use `PUT items/order/`.
        """
        reading_list = self.get_object()
        serializer = ReadingListItemIssueTypeSerializer(
            data=request.data, many=True, allow_empty=False, max_length=MAX_ISSUE_ORDER_LENGTH
        )
        serializer.is_valid(raise_exception=True)
        issue_types = {entry["id"]: entry["issue_type"] for entry in serializer.validated_data}
        with transaction.atomic():
            self._lock_for_write(reading_list)
            try:
                updated_count = set_reading_list_item_issue_types(reading_list, issue_types)
            except UnknownItemsError as error:
                # Keyed like the duplicate-id error the list serializer raises.
                raise ValidationError(
                    {api_settings.NON_FIELD_ERRORS_KEY: [unknown_items_message(error.item_ids)]}
                ) from None
        return Response({"updated_count": updated_count})

    @extend_schema(
        request=ReadingListRemoveItemsSerializer,
        responses={200: ReadingListRemoveItemsResponseSerializer},
        filters=False,
    )
    @action(detail=True, methods=["post"], url_path="items/remove")
    def remove_items(self, request, pk=None):
        """Remove several items from this reading list at once.

        Give either `issue_ids` or `item_ids`. Ids that match no item of this
        list are skipped and returned in `skipped_ids`, so retrying is safe. The
        remaining items are renumbered 1..n.
        """
        reading_list = self.get_object()
        serializer = ReadingListRemoveItemsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            self._lock_for_write(reading_list)
            removed_count, skipped_ids = remove_reading_list_items(
                reading_list, **serializer.validated_data
            )
        return Response({"removed_count": removed_count, "skipped_ids": skipped_ids})

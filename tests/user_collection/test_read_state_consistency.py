"""Tests keeping is_read/date_read consistent with read dates, and related form checks."""

import importlib
from datetime import UTC, datetime
from types import SimpleNamespace

from django.apps import apps
from django.contrib.admin import site
from django.test import RequestFactory
from django.urls import reverse
from rest_framework import status

from user_collection.models import CollectionItem, ReadDate

HTTP_200_OK = 200
HTTP_302_FOUND = 302

JAN = datetime(2024, 1, 15, 12, 0, tzinfo=UTC)
MAR = datetime(2024, 3, 15, 12, 0, tzinfo=UTC)
JUN = datetime(2024, 6, 15, 12, 0, tzinfo=UTC)

resync_migration = importlib.import_module("user_collection.migrations.0008_resync_read_state")


def _with_stale_date_read(item):
    """Give ``item`` reads in January and June but a date_read of January, as a
    backdated read used to leave it."""
    ReadDate.objects.create(collection_item=item, read_date=JUN)
    ReadDate.objects.create(collection_item=item, read_date=JAN)
    CollectionItem.objects.filter(pk=item.pk).update(is_read=True, date_read=JAN)
    item.refresh_from_db()
    return item


def _form_data(item, **overrides):
    return {
        "issue": item.issue_id,
        "quantity": item.quantity,
        "book_format": item.book_format,
        "is_read": item.is_read,
        **overrides,
    }


class TestSyncReadState:
    def test_add_read_date_corrects_a_stale_date_read(self, collection_item):
        _with_stale_date_read(collection_item)

        collection_item.add_read_date(MAR)

        collection_item.refresh_from_db()
        assert collection_item.date_read == JUN

    def test_resync_migration_fixes_only_inconsistent_items(
        self, collection_item, collection_item_with_details, create_collection_issue
    ):
        stale = _with_stale_date_read(collection_item)
        # Marked unread by the old form while it still had a read date.
        unread = collection_item_with_details
        ReadDate.objects.create(collection_item=unread, read_date=MAR)
        # Read without a recorded date (e.g. bulk-added as read): left alone.
        dateless = CollectionItem.objects.create(
            user=stale.user, issue=create_collection_issue("50"), is_read=True
        )
        consistent = CollectionItem.objects.create(
            user=stale.user, issue=create_collection_issue("51")
        )
        consistent.add_read_date(MAR)
        consistent.refresh_from_db()

        resync_migration.resync_read_state(apps, None)

        for item in (stale, unread, dateless, consistent):
            item.refresh_from_db()
        assert (stale.is_read, stale.date_read) == (True, JUN)
        assert (unread.is_read, unread.date_read) == (True, MAR)
        assert (dateless.is_read, dateless.date_read) == (True, None)
        untouched = CollectionItem.objects.get(pk=consistent.pk)
        assert untouched.modified == consistent.modified


class TestAdminResyncsReadState:
    def _request(self, create_user):
        request = RequestFactory().post("/")
        request.user = create_user(is_superuser=True, is_staff=True)
        return request

    def test_inline_deleting_the_only_read_date(self, create_user, collection_item):
        collection_item.add_read_date(JUN)
        read_date = collection_item.read_dates.get()
        read_date.delete()  # What the inline formset's save() does for a deleted row.
        formset = SimpleNamespace(
            model=ReadDate,
            new_objects=[],
            changed_objects=[],
            deleted_objects=[read_date],
            save=lambda: None,
        )

        site._registry[CollectionItem].save_formset(
            self._request(create_user), SimpleNamespace(instance=collection_item), formset, True
        )

        collection_item.refresh_from_db()
        assert (collection_item.is_read, collection_item.date_read) == (False, None)

    def test_read_date_admin_add(self, client, create_user, collection_item):
        client.force_login(create_user(is_superuser=True, is_staff=True))

        resp = client.post(
            reverse("admin:user_collection_readdate_add"),
            {
                "collection_item": collection_item.pk,
                "read_date_0": "2024-06-15",
                "read_date_1": "12:00:00",
            },
        )

        assert resp.status_code == HTTP_302_FOUND
        collection_item.refresh_from_db()
        assert collection_item.is_read is True
        assert collection_item.date_read == collection_item.read_dates.get().read_date

    def test_read_date_admin_delete_view(self, client, create_user, collection_item):
        collection_item.add_read_date(JAN)
        collection_item.add_read_date(JUN)
        client.force_login(create_user(is_superuser=True, is_staff=True))
        latest = collection_item.read_dates.get(read_date=JUN)

        client.post(
            reverse("admin:user_collection_readdate_delete", args=[latest.pk]), {"post": "yes"}
        )

        collection_item.refresh_from_db()
        assert collection_item.date_read == JAN

    def test_read_date_admin_bulk_delete_action(self, client, create_user, collection_item):
        collection_item.add_read_date(JUN)
        client.force_login(create_user(is_superuser=True, is_staff=True))

        client.post(
            reverse("admin:user_collection_readdate_changelist"),
            {
                "action": "delete_selected",
                "_selected_action": [collection_item.read_dates.get().pk],
                "post": "yes",
            },
        )

        collection_item.refresh_from_db()
        assert (collection_item.is_read, collection_item.date_read) == (False, None)


class TestCollectionItemForm:
    def test_switching_to_an_owned_issue_is_a_form_error(
        self, client, collection_user, collection_item, collection_item_with_details, test_password
    ):
        client.login(username=collection_user.username, password=test_password)

        resp = client.post(
            reverse("user_collection:update", kwargs={"pk": collection_item.pk}),
            _form_data(collection_item, issue=collection_item_with_details.issue_id),
        )

        assert resp.status_code == HTTP_200_OK
        assert resp.context["form"].errors["issue"] == ["This issue is already in your collection."]
        collection_item.refresh_from_db()
        assert collection_item.issue_id != collection_item_with_details.issue_id

    def test_unticking_read_with_read_dates_is_a_form_error(
        self, client, collection_user, collection_item, test_password
    ):
        collection_item.add_read_date(JUN)
        client.login(username=collection_user.username, password=test_password)

        resp = client.post(
            reverse("user_collection:update", kwargs={"pk": collection_item.pk}),
            _form_data(collection_item, is_read=False),
        )

        assert resp.status_code == HTTP_200_OK
        assert "is_read" in resp.context["form"].errors
        collection_item.refresh_from_db()
        assert (collection_item.is_read, collection_item.date_read) == (True, JUN)

    def test_unticking_read_without_read_dates_clears_date_read(
        self, client, collection_user, collection_item, test_password
    ):
        CollectionItem.objects.filter(pk=collection_item.pk).update(is_read=True, date_read=JUN)
        collection_item.refresh_from_db()
        client.login(username=collection_user.username, password=test_password)

        client.post(
            reverse("user_collection:update", kwargs={"pk": collection_item.pk}),
            _form_data(collection_item, is_read=False),
        )

        collection_item.refresh_from_db()
        assert (collection_item.is_read, collection_item.date_read) == (False, None)

    def test_editing_a_read_item_without_dates_adds_no_read_date(
        self, client, collection_user, collection_item, test_password
    ):
        # Bulk-added as read: read, but no date recorded.
        CollectionItem.objects.filter(pk=collection_item.pk).update(is_read=True)
        collection_item.refresh_from_db()
        client.login(username=collection_user.username, password=test_password)

        client.post(
            reverse("user_collection:update", kwargs={"pk": collection_item.pk}),
            _form_data(collection_item, quantity=3),
        )

        collection_item.refresh_from_db()
        assert collection_item.quantity == 3
        assert collection_item.read_dates.count() == 0


class TestStableOrdering:
    def test_paginated_lists_end_with_a_unique_tiebreak(
        self, client, collection_user, collection_item, collection_issue_2, test_password
    ):
        collection_item.add_read_date(JUN)
        client.login(username=collection_user.username, password=test_password)

        for url_name, tiebreak in (
            ("user_collection:list", "pk"),
            ("user_collection:history", "-pk"),
            ("user_collection:missing-list", "pk"),
        ):
            resp = client.get(reverse(url_name))
            assert resp.context["paginator"].object_list.query.order_by[-1] == tiebreak

        url = reverse(
            "user_collection:missing-detail", kwargs={"series_id": collection_issue_2.series_id}
        )
        resp = client.get(url)
        assert resp.context["paginator"].object_list.query.order_by[-1] == "pk"


def test_api_missing_issues_unknown_series_is_404(api_client, collection_user):
    api_client.force_authenticate(user=collection_user)

    resp = api_client.get(reverse("api:collection-missing-issues", kwargs={"series_id": 999999}))

    assert resp.status_code == status.HTTP_404_NOT_FOUND

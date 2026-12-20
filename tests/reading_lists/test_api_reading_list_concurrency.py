"""Tests for locking, races and query counts in reading list writes."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework import status

from api.v1_0.serializers import ReadingListWriteSerializer
from api.v1_0.views import reading_list as reading_list_views
from comicsdb.models import common
from reading_lists.models import ReadingList, ReadingListItem
from reading_lists.signals import bulk_item_change
from tests.reading_lists.api_helpers import (
    add_items_url,
    detail_url,
    item_ids,
    remove_item_url,
    remove_items_url,
    set_order_url,
    update_item_url,
    update_items_url,
)


def test_concurrent_duplicate_name_returns_400(api_client, public_reading_list, monkeypatch):
    """A name taken after validation ran still gives a 400, not a 500."""
    # Simulate the race: validation passes once, then the INSERT hits the constraint.
    original_validate = ReadingListWriteSerializer.validate
    calls = {"count": 0}

    def validate_once(self, attrs):
        calls["count"] += 1
        if calls["count"] == 1:
            return attrs
        return original_validate(self, attrs)

    monkeypatch.setattr(ReadingListWriteSerializer, "validate", validate_once)
    api_client.force_authenticate(user=public_reading_list.user)
    resp = api_client.post(
        reverse("api:reading_list-list"), {"name": public_reading_list.name}, format="json"
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    # Same shape as the usual 400: a list of messages, not a bare string.
    assert isinstance(resp.data["name"], list)


# Locking and query counts
def test_item_writes_lock_the_reading_list(
    api_client, reading_list_with_issues, reading_list_item, series_with_multiple_issues
):
    _series, issues = series_with_multiple_issues
    api_client.force_authenticate(user=reading_list_with_issues.user)
    requests = [
        lambda: api_client.post(
            add_items_url(reading_list_with_issues), {"issue_ids": [issues[0].pk]}, format="json"
        ),
        lambda: api_client.patch(
            update_item_url(reading_list_with_issues, reading_list_item),
            {"order": 2},
            format="json",
        ),
        lambda: api_client.put(
            set_order_url(reading_list_with_issues),
            {"item_ids": item_ids(reading_list_with_issues)[::-1]},
            format="json",
        ),
        lambda: api_client.patch(
            update_items_url(reading_list_with_issues),
            [{"id": reading_list_item.pk, "issue_type": "CORE"}],
            format="json",
        ),
        lambda: api_client.delete(remove_item_url(reading_list_with_issues, reading_list_item)),
        lambda: api_client.post(
            remove_items_url(reading_list_with_issues),
            {"item_ids": item_ids(reading_list_with_issues)},
            format="json",
        ),
    ]
    for send in requests:
        with CaptureQueriesContext(connection) as ctx:
            resp = send()
        assert resp.status_code < 300
        assert any(
            "FOR UPDATE" in query["sql"] and "reading_lists_readinglist" in query["sql"]
            for query in ctx.captured_queries
        )


def test_add_at_beginning_query_count_is_constant(
    api_client, reading_list_with_many_issues, series_with_multiple_issues
):
    """Shifting existing items is one bulk update, not one UPDATE per item."""
    _series, issues = series_with_multiple_issues
    api_client.force_authenticate(user=reading_list_with_many_issues.user)
    with CaptureQueriesContext(connection) as ctx:
        resp = api_client.post(
            add_items_url(reading_list_with_many_issues),
            {"issue_ids": [issues[0].pk], "position": "beginning"},
            format="json",
        )
    assert resp.status_code == status.HTTP_201_CREATED
    # The list holds 60 items; a per-item save would be well over 100 queries.
    assert len(ctx.captured_queries) < 30
    first = reading_list_with_many_issues.reading_list_items.order_by("order").first()
    assert first.issue_id == issues[0].pk


# Slug races
def test_create_retries_when_slug_was_taken(api_client, reading_list_user, other_user, monkeypatch):
    """Losing the race for a slug to another user's new list retries with a fresh one."""
    ReadingList.objects.create(user=other_user, name="Secret Wars")  # slug "secret-wars"
    real_generate = common.generate_slug_from_name
    calls = {"count": 0}

    def stale_then_real(instance):
        # The first attempt sees the slug table as it was before the other insert.
        calls["count"] += 1
        return "secret-wars" if calls["count"] == 1 else real_generate(instance)

    monkeypatch.setattr(common, "generate_slug_from_name", stale_then_real)
    api_client.force_authenticate(user=reading_list_user)
    resp = api_client.post(reverse("api:reading_list-list"), {"name": "Secret Wars"}, format="json")
    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.data["slug"] == "secret-wars-1"
    assert calls["count"] == 2


def test_destroy_locks_the_reading_list(api_client, reading_list_with_issues):
    """Deleting takes the list lock first, in the same order as item writes."""
    api_client.force_authenticate(user=reading_list_with_issues.user)
    with CaptureQueriesContext(connection) as ctx:
        resp = api_client.delete(detail_url(reading_list_with_issues))
    assert resp.status_code == status.HTTP_204_NO_CONTENT
    lock_index = next(
        i
        for i, query in enumerate(ctx.captured_queries)
        if "FOR UPDATE" in query["sql"] and "reading_lists_readinglist" in query["sql"]
    )
    first_item_delete = next(
        i
        for i, query in enumerate(ctx.captured_queries)
        if query["sql"].startswith('DELETE FROM "reading_lists_readinglistitem"')
    )
    assert lock_index < first_item_delete


# An issue deleted between validation and the insert
def test_add_items_issue_deleted_after_validation_returns_400(
    api_client, public_reading_list, reading_list_issue_1, reading_list_issue_2, monkeypatch
):
    # Delete the issue once the request is past validation, outside the savepoint
    # the insert runs in (as another request's delete would be).
    real_lock = reading_list_views.ReadingListViewSet._lock_reading_list
    deleted_pk = reading_list_issue_2.pk

    def delete_then_lock(reading_list):
        reading_list_issue_2.delete()
        return real_lock(reading_list)

    monkeypatch.setattr(
        reading_list_views.ReadingListViewSet, "_lock_reading_list", staticmethod(delete_then_lock)
    )
    api_client.force_authenticate(user=public_reading_list.user)
    resp = api_client.post(
        add_items_url(public_reading_list),
        {"issue_ids": [reading_list_issue_1.pk, deleted_pk]},
        format="json",
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert str(deleted_pk) in str(resp.data["issue_ids"])
    assert not public_reading_list.reading_list_items.exists()


# An edit racing a delete
def test_patch_after_list_deleted_does_not_recreate_it(
    api_client, public_reading_list, monkeypatch
):
    """A PATCH whose list is deleted after it was loaded is a 404, not a re-INSERT."""
    real_get_object = reading_list_views.ReadingListViewSet.get_object

    def get_then_delete(view):
        reading_list = real_get_object(view)
        if view.request.method == "PATCH":
            ReadingList.objects.filter(pk=reading_list.pk).delete()
        return reading_list

    monkeypatch.setattr(reading_list_views.ReadingListViewSet, "get_object", get_then_delete)
    api_client.force_authenticate(user=public_reading_list.user)
    resp = api_client.patch(detail_url(public_reading_list), {"desc": "Edited"}, format="json")
    assert resp.status_code == status.HTTP_404_NOT_FOUND
    assert not ReadingList.objects.filter(pk=public_reading_list.pk).exists()


def _lock_after(monkeypatch, change):
    """Run ``change(reading_list)`` just before the view takes the list lock."""
    real_lock = reading_list_views.ReadingListViewSet._lock_reading_list

    def change_then_lock(reading_list):
        change(reading_list)
        return real_lock(reading_list)

    monkeypatch.setattr(
        reading_list_views.ReadingListViewSet, "_lock_reading_list", staticmethod(change_then_lock)
    )


def test_patch_keeps_fields_changed_meanwhile(
    api_client, public_reading_list, private_reading_list, monkeypatch
):
    """A PATCH re-reads the list under the lock, so it can't undo another request's link."""
    _lock_after(
        monkeypatch,
        lambda reading_list: ReadingList.objects.filter(pk=reading_list.pk).update(
            next=private_reading_list
        ),
    )
    api_client.force_authenticate(user=public_reading_list.user)
    resp = api_client.patch(detail_url(public_reading_list), {"desc": "Edited"}, format="json")
    assert resp.status_code == status.HTTP_200_OK
    public_reading_list.refresh_from_db()
    assert public_reading_list.desc == "Edited"
    assert public_reading_list.next == private_reading_list


def test_patch_rechecks_permission_under_lock(
    api_client, public_reading_list, metron_user, monkeypatch
):
    """A list reassigned to Metron before the lock can't be edited by its old owner."""
    _lock_after(
        monkeypatch,
        lambda reading_list: ReadingList.objects.filter(pk=reading_list.pk).update(
            user=metron_user
        ),
    )
    api_client.force_authenticate(user=public_reading_list.user)
    resp = api_client.patch(detail_url(public_reading_list), {"desc": "Edited"}, format="json")
    assert resp.status_code == status.HTTP_403_FORBIDDEN
    # The simulated concurrent change ran inside this request's transaction, which the
    # 4xx rolls back, so only the outcome of the request itself can be checked here.
    public_reading_list.refresh_from_db()
    assert public_reading_list.desc != "Edited"


def test_create_then_deleted_before_response_is_404(api_client, reading_list_user, monkeypatch):
    """A list deleted between the create's commit and its response is a 404, not a 500."""
    real_save = reading_list_views.ReadingListViewSet._save

    def save_then_delete(serializer, **kwargs):
        reading_list = real_save(serializer, **kwargs)
        ReadingList.objects.filter(pk=reading_list.pk).delete()
        return reading_list

    monkeypatch.setattr(
        reading_list_views.ReadingListViewSet, "_save", staticmethod(save_then_delete)
    )
    api_client.force_authenticate(user=reading_list_user)
    resp = api_client.post(reverse("api:reading_list-list"), {"name": "Gone"}, format="json")
    assert resp.status_code == status.HTTP_404_NOT_FOUND


# Bulk item writes
def test_bulk_item_writes_query_count_is_constant(api_client, reading_list_with_many_issues):
    """Reordering, re-typing and removing 60 items take a handful of queries, not 60+."""
    ids = item_ids(reading_list_with_many_issues)
    api_client.force_authenticate(user=reading_list_with_many_issues.user)
    requests = [
        lambda: api_client.put(
            set_order_url(reading_list_with_many_issues), {"item_ids": ids[::-1]}, format="json"
        ),
        lambda: api_client.patch(
            update_items_url(reading_list_with_many_issues),
            [{"id": pk, "issue_type": "TIE_IN"} for pk in ids],
            format="json",
        ),
        lambda: api_client.post(
            remove_items_url(reading_list_with_many_issues),
            {"item_ids": ids[::2]},
            format="json",
        ),
    ]
    for send in requests:
        with CaptureQueriesContext(connection) as ctx:
            resp = send()
        assert resp.status_code < 300
        assert len(ctx.captured_queries) < 20
    assert reading_list_with_many_issues.reading_list_items.count() == 30


def test_bulk_remove_bumps_modified_once(api_client, reading_list_with_many_issues):
    """The per-item post_delete signal is skipped; the list row is updated once."""
    api_client.force_authenticate(user=reading_list_with_many_issues.user)
    with CaptureQueriesContext(connection) as ctx:
        resp = api_client.post(
            remove_items_url(reading_list_with_many_issues),
            {"item_ids": item_ids(reading_list_with_many_issues)[:10]},
            format="json",
        )
    assert resp.status_code == status.HTTP_200_OK
    list_updates = [
        query
        for query in ctx.captured_queries
        if query["sql"].startswith('UPDATE "reading_lists_readinglist" ')
    ]
    assert len(list_updates) == 1


def test_bulk_change_does_not_skip_signal_for_other_lists(
    reading_list_with_issues, public_reading_list, reading_list_issue_1
):
    """Suppressing the signal for one list in bulk leaves other lists' items alone."""
    public_reading_list.refresh_from_db()
    before = public_reading_list.modified
    with bulk_item_change(reading_list_with_issues.pk):
        ReadingListItem.objects.create(
            reading_list=public_reading_list, issue=reading_list_issue_1, order=1
        )
    public_reading_list.refresh_from_db()
    assert public_reading_list.modified > before


def test_set_order_from_stale_read_returns_400(
    api_client, reading_list_with_issues, series_with_multiple_issues, monkeypatch
):
    """An item added after the client read the list makes the new order a 400, not a loss."""
    _series, issues = series_with_multiple_issues
    ids = item_ids(reading_list_with_issues)
    added = {}

    def add_item(reading_list):
        added["item"] = ReadingListItem.objects.create(
            reading_list=reading_list, issue=issues[0], order=4
        )

    _lock_after(monkeypatch, add_item)
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.put(
        set_order_url(reading_list_with_issues), {"item_ids": ids[::-1]}, format="json"
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert str(added["item"].pk) in str(resp.data["item_ids"])


@pytest.mark.parametrize(
    "write",
    [
        "add_items",
        "update_item",
        "remove_item",
        "set_order",
        "update_items",
        "remove_items",
        "destroy",
    ],
)
def test_writes_recheck_permission_under_lock(
    api_client,
    reading_list_with_issues,
    reading_list_item,
    series_with_multiple_issues,
    metron_user,
    monkeypatch,
    write,
):
    """A list given to another owner before the lock can't be changed by its old owner."""
    _series, issues = series_with_multiple_issues
    reading_list = reading_list_with_issues
    ids = item_ids(reading_list)
    requests = {
        "add_items": lambda: api_client.post(
            add_items_url(reading_list), {"issue_ids": [issues[0].pk]}, format="json"
        ),
        "update_item": lambda: api_client.patch(
            update_item_url(reading_list, reading_list_item), {"order": 3}, format="json"
        ),
        "remove_item": lambda: api_client.delete(remove_item_url(reading_list, reading_list_item)),
        "set_order": lambda: api_client.put(
            set_order_url(reading_list), {"item_ids": ids[::-1]}, format="json"
        ),
        "update_items": lambda: api_client.patch(
            update_items_url(reading_list),
            [{"id": reading_list_item.pk, "issue_type": "CORE"}],
            format="json",
        ),
        "remove_items": lambda: api_client.post(
            remove_items_url(reading_list), {"item_ids": ids}, format="json"
        ),
        "destroy": lambda: api_client.delete(detail_url(reading_list)),
    }
    _lock_after(
        monkeypatch,
        lambda locked: ReadingList.objects.filter(pk=locked.pk).update(user=metron_user),
    )
    api_client.force_authenticate(user=reading_list.user)
    resp = requests[write]()
    assert resp.status_code == status.HTTP_403_FORBIDDEN
    # The simulated reassignment ran inside the request's transaction, which the
    # 403 rolls back, so check that the request itself changed nothing.
    assert ReadingList.objects.filter(pk=reading_list.pk).exists()
    assert item_ids(reading_list) == ids
    assert not reading_list.reading_list_items.exclude(issue_type="").exists()

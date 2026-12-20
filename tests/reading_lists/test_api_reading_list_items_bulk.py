"""Tests for reordering, re-typing and removing reading list items in bulk through the API."""

import pytest
from django.urls import resolve
from rest_framework import status

from api.v1_0.serializers import reading_list as reading_list_serializers
from reading_lists.forms import MAX_ISSUE_ORDER_LENGTH
from reading_lists.models import ReadingList, ReadingListItem
from tests.reading_lists.api_helpers import (
    item_ids,
    item_issue_ids,
    item_orders,
    remove_items_url,
    set_order_url,
    update_items_url,
)


# Set the full order
def test_set_order(api_client, reading_list_with_issues):
    api_client.force_authenticate(user=reading_list_with_issues.user)
    first, second, third = item_ids(reading_list_with_issues)
    before = reading_list_with_issues.modified
    resp = api_client.put(
        set_order_url(reading_list_with_issues),
        {"item_ids": [third, first, second]},
        format="json",
    )
    assert resp.status_code == status.HTTP_204_NO_CONTENT
    assert item_ids(reading_list_with_issues) == [third, first, second]
    assert item_orders(reading_list_with_issues) == [1, 2, 3]
    reading_list_with_issues.refresh_from_db()
    assert reading_list_with_issues.modified > before


def test_set_order_closes_gaps(api_client, reading_list_with_issues):
    for item in reading_list_with_issues.reading_list_items.all():
        item.order *= 10
        item.save()
    ids = item_ids(reading_list_with_issues)
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.put(set_order_url(reading_list_with_issues), {"item_ids": ids}, format="json")
    assert resp.status_code == status.HTTP_204_NO_CONTENT
    assert item_orders(reading_list_with_issues) == [1, 2, 3]


def test_set_order_unchanged_does_not_bump_modified(api_client, reading_list_with_issues):
    reading_list_with_issues.refresh_from_db()
    before = reading_list_with_issues.modified
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.put(
        set_order_url(reading_list_with_issues),
        {"item_ids": item_ids(reading_list_with_issues)},
        format="json",
    )
    assert resp.status_code == status.HTTP_204_NO_CONTENT
    reading_list_with_issues.refresh_from_db()
    assert reading_list_with_issues.modified == before


def test_set_order_missing_item_names_it(api_client, reading_list_with_issues):
    first, second, third = item_ids(reading_list_with_issues)
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.put(
        set_order_url(reading_list_with_issues), {"item_ids": [second, first]}, format="json"
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert str(third) in str(resp.data["item_ids"])
    assert item_ids(reading_list_with_issues) == [first, second, third]


def test_set_order_unknown_item_names_it(
    api_client, reading_list_with_issues, metron_reading_list_with_issues
):
    other_list_item = metron_reading_list_with_issues.reading_list_items.first()
    ids = item_ids(reading_list_with_issues)
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.put(
        set_order_url(reading_list_with_issues),
        {"item_ids": [*reversed(ids), other_list_item.pk]},
        format="json",
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert str(other_list_item.pk) in str(resp.data["item_ids"])
    assert item_ids(reading_list_with_issues) == ids


def test_set_order_duplicates_names_them(api_client, reading_list_with_issues):
    first, second, third = item_ids(reading_list_with_issues)
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.put(
        set_order_url(reading_list_with_issues),
        {"item_ids": [third, second, first, second]},
        format="json",
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert str(second) in str(resp.data["item_ids"])
    assert item_ids(reading_list_with_issues) == [first, second, third]


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"item_ids": []},
        {"item_ids": ["abc"]},
        {"item_ids": [0]},
        {"item_ids": list(range(1, MAX_ISSUE_ORDER_LENGTH + 2))},
    ],
)
def test_set_order_invalid_payload(api_client, reading_list_with_issues, payload):
    ids = item_ids(reading_list_with_issues)
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.put(set_order_url(reading_list_with_issues), payload, format="json")
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert item_ids(reading_list_with_issues) == ids


def test_set_order_list_longer_than_cap(api_client, reading_list_with_issues, monkeypatch):
    """A list with more items than the id cap can still be reordered as a whole."""
    monkeypatch.setattr(reading_list_serializers, "MAX_ISSUE_ORDER_LENGTH", 2)
    ids = item_ids(reading_list_with_issues)
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.put(
        set_order_url(reading_list_with_issues), {"item_ids": ids[::-1]}, format="json"
    )
    assert resp.status_code == status.HTTP_204_NO_CONTENT
    assert item_ids(reading_list_with_issues) == ids[::-1]


def test_set_order_more_ids_than_list_and_cap(api_client, reading_list_with_issues, monkeypatch):
    monkeypatch.setattr(reading_list_serializers, "MAX_ISSUE_ORDER_LENGTH", 2)
    ids = item_ids(reading_list_with_issues)
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.put(
        set_order_url(reading_list_with_issues),
        {"item_ids": [*ids, 999998, 999999]},
        format="json",
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert "3" in str(resp.data["item_ids"])
    assert "999999" not in str(resp.data["item_ids"])
    assert item_ids(reading_list_with_issues) == ids


def test_set_order_non_owner_forbidden(api_client, other_user, reading_list_with_issues):
    ids = item_ids(reading_list_with_issues)
    api_client.force_authenticate(user=other_user)
    resp = api_client.put(
        set_order_url(reading_list_with_issues), {"item_ids": ids[::-1]}, format="json"
    )
    assert resp.status_code == status.HTTP_403_FORBIDDEN
    assert item_ids(reading_list_with_issues) == ids


def test_set_order_private_list_of_other_user_404(api_client, other_user, private_reading_list):
    api_client.force_authenticate(user=other_user)
    resp = api_client.put(set_order_url(private_reading_list), {"item_ids": [1]}, format="json")
    assert resp.status_code == status.HTTP_404_NOT_FOUND


def test_editor_group_can_set_order_of_metron_list(
    api_client, reading_list_editor_user, metron_reading_list_with_issues
):
    ids = item_ids(metron_reading_list_with_issues)
    api_client.force_authenticate(user=reading_list_editor_user)
    resp = api_client.put(
        set_order_url(metron_reading_list_with_issues), {"item_ids": ids[::-1]}, format="json"
    )
    assert resp.status_code == status.HTTP_204_NO_CONTENT
    assert item_ids(metron_reading_list_with_issues) == ids[::-1]


# Bulk issue types
def test_update_items_issue_types(api_client, reading_list_with_issues):
    first, second, third = reading_list_with_issues.reading_list_items.order_by("order")
    third.issue_type = ReadingListItem.IssueType.CORE
    third.save()
    reading_list_with_issues.refresh_from_db()
    before = reading_list_with_issues.modified
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.patch(
        update_items_url(reading_list_with_issues),
        [
            {"id": first.pk, "issue_type": "TIE_IN"},
            {"id": second.pk, "issue_type": "Prologue"},
            {"id": third.pk, "issue_type": ""},
        ],
        format="json",
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data == {"updated_count": 3}
    types = dict(reading_list_with_issues.reading_list_items.values_list("pk", "issue_type"))
    assert types == {
        first.pk: ReadingListItem.IssueType.TIE_IN,
        second.pk: ReadingListItem.IssueType.PROLOGUE,
        third.pk: "",
    }
    assert item_ids(reading_list_with_issues) == [first.pk, second.pk, third.pk]
    reading_list_with_issues.refresh_from_db()
    assert reading_list_with_issues.modified > before


def test_update_items_unchanged_does_not_bump_modified(api_client, reading_list_with_issues):
    item = reading_list_with_issues.reading_list_items.first()
    reading_list_with_issues.refresh_from_db()
    before = reading_list_with_issues.modified
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.patch(
        update_items_url(reading_list_with_issues),
        [{"id": item.pk, "issue_type": ""}],
        format="json",
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data == {"updated_count": 0}
    reading_list_with_issues.refresh_from_db()
    assert reading_list_with_issues.modified == before


def test_update_items_item_from_other_list_changes_nothing(
    api_client, reading_list_with_issues, metron_reading_list_with_issues
):
    item = reading_list_with_issues.reading_list_items.first()
    other_list_item = metron_reading_list_with_issues.reading_list_items.first()
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.patch(
        update_items_url(reading_list_with_issues),
        [
            {"id": item.pk, "issue_type": "TIE_IN"},
            {"id": other_list_item.pk, "issue_type": "TIE_IN"},
        ],
        format="json",
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert str(other_list_item.pk) in str(resp.data)
    item.refresh_from_db()
    other_list_item.refresh_from_db()
    assert item.issue_type == ""
    assert other_list_item.issue_type == ""


def test_update_items_duplicates_names_them(api_client, reading_list_with_issues):
    item = reading_list_with_issues.reading_list_items.first()
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.patch(
        update_items_url(reading_list_with_issues),
        [{"id": item.pk, "issue_type": "TIE_IN"}, {"id": item.pk, "issue_type": "CORE"}],
        format="json",
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert str(item.pk) in str(resp.data)
    item.refresh_from_db()
    assert item.issue_type == ""


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"id": 1, "issue_type": "TIE_IN"},
        [{"id": 1}],
        [{"issue_type": "TIE_IN"}],
        [{"id": 1, "issue_type": "BOGUS"}],
        [{"id": 1, "order": 2}],
        [{"id": pk, "issue_type": "CORE"} for pk in range(1, MAX_ISSUE_ORDER_LENGTH + 2)],
    ],
)
def test_update_items_invalid_payload(api_client, reading_list_with_issues, payload):
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.patch(update_items_url(reading_list_with_issues), payload, format="json")
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert not reading_list_with_issues.reading_list_items.exclude(issue_type="").exists()


def test_update_items_refuses_order(api_client, reading_list_with_issues):
    """An entry with an order is a 400 pointing to items/order/, not a silent no-op."""
    item = reading_list_with_issues.reading_list_items.get(order=3)
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.patch(
        update_items_url(reading_list_with_issues),
        [{"id": item.pk, "issue_type": "CORE", "order": 1}],
        format="json",
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert "items/order/" in str(resp.data[0]["order"])
    item.refresh_from_db()
    assert item.order == 3
    assert item.issue_type == ""


def test_update_items_refuses_unknown_field(api_client, reading_list_with_issues):
    item = reading_list_with_issues.reading_list_items.first()
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.patch(
        update_items_url(reading_list_with_issues),
        [{"id": item.pk, "issue_type": "CORE", "issuetype": "TIE_IN"}],
        format="json",
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert "issuetype" in resp.data[0]
    item.refresh_from_db()
    assert item.issue_type == ""


def test_update_items_one_bad_entry_changes_nothing(api_client, reading_list_with_issues):
    first, second, _third = reading_list_with_issues.reading_list_items.order_by("order")
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.patch(
        update_items_url(reading_list_with_issues),
        [{"id": first.pk, "issue_type": "CORE"}, {"id": second.pk, "issue_type": "BOGUS"}],
        format="json",
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    first.refresh_from_db()
    assert first.issue_type == ""


def test_update_items_non_owner_forbidden(api_client, other_user, reading_list_with_issues):
    item = reading_list_with_issues.reading_list_items.first()
    api_client.force_authenticate(user=other_user)
    resp = api_client.patch(
        update_items_url(reading_list_with_issues),
        [{"id": item.pk, "issue_type": "CORE"}],
        format="json",
    )
    assert resp.status_code == status.HTTP_403_FORBIDDEN
    item.refresh_from_db()
    assert item.issue_type == ""


# Bulk remove
def test_remove_items_by_issue_ids(
    api_client, reading_list_with_issues, reading_list_issue_1, reading_list_issue_3
):
    reading_list_with_issues.refresh_from_db()
    before = reading_list_with_issues.modified
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.post(
        remove_items_url(reading_list_with_issues),
        {"issue_ids": [reading_list_issue_3.pk, reading_list_issue_1.pk]},
        format="json",
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data == {"removed_count": 2, "skipped_ids": []}
    assert len(item_issue_ids(reading_list_with_issues)) == 1
    assert item_orders(reading_list_with_issues) == [1]
    reading_list_with_issues.refresh_from_db()
    assert reading_list_with_issues.modified > before


def test_remove_items_by_item_ids_renumbers(api_client, reading_list_with_many_issues):
    ids = item_ids(reading_list_with_many_issues)
    to_remove = ids[::3]
    api_client.force_authenticate(user=reading_list_with_many_issues.user)
    resp = api_client.post(
        remove_items_url(reading_list_with_many_issues), {"item_ids": to_remove}, format="json"
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["removed_count"] == len(to_remove)
    remaining = [pk for pk in ids if pk not in to_remove]
    assert item_ids(reading_list_with_many_issues) == remaining
    assert item_orders(reading_list_with_many_issues) == list(range(1, len(remaining) + 1))


def test_remove_items_skips_ids_not_on_list(
    api_client, reading_list_with_issues, metron_reading_list_with_issues
):
    item = reading_list_with_issues.reading_list_items.first()
    other_list_item = metron_reading_list_with_issues.reading_list_items.first()
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.post(
        remove_items_url(reading_list_with_issues),
        {"item_ids": [item.pk, other_list_item.pk, 999999, item.pk]},
        format="json",
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data == {"removed_count": 1, "skipped_ids": [other_list_item.pk, 999999]}
    assert ReadingListItem.objects.filter(pk=other_list_item.pk).exists()


def test_remove_items_retry_is_harmless(api_client, reading_list_with_issues):
    reading_list_with_issues.refresh_from_db()
    item = reading_list_with_issues.reading_list_items.first()
    api_client.force_authenticate(user=reading_list_with_issues.user)
    url = remove_items_url(reading_list_with_issues)
    api_client.post(url, {"item_ids": [item.pk]}, format="json")
    reading_list_with_issues.refresh_from_db()
    before = reading_list_with_issues.modified
    resp = api_client.post(url, {"item_ids": [item.pk]}, format="json")
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data == {"removed_count": 0, "skipped_ids": [item.pk]}
    reading_list_with_issues.refresh_from_db()
    assert reading_list_with_issues.modified == before


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"issue_ids": [1], "item_ids": [1]},
        {"issue_ids": []},
        {"item_ids": ["abc"]},
        {"item_ids": list(range(1, MAX_ISSUE_ORDER_LENGTH + 2))},
    ],
)
def test_remove_items_invalid_payload(api_client, reading_list_with_issues, payload):
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.post(remove_items_url(reading_list_with_issues), payload, format="json")
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert reading_list_with_issues.reading_list_items.count() == 3


def test_remove_items_non_owner_forbidden(api_client, other_user, reading_list_with_issues):
    api_client.force_authenticate(user=other_user)
    resp = api_client.post(
        remove_items_url(reading_list_with_issues),
        {"item_ids": item_ids(reading_list_with_issues)},
        format="json",
    )
    assert resp.status_code == status.HTTP_403_FORBIDDEN
    assert reading_list_with_issues.reading_list_items.count() == 3


def test_editor_group_can_remove_from_metron_list(
    api_client, reading_list_editor_user, metron_reading_list_with_issues
):
    api_client.force_authenticate(user=reading_list_editor_user)
    resp = api_client.post(
        remove_items_url(metron_reading_list_with_issues),
        {"item_ids": item_ids(metron_reading_list_with_issues)},
        format="json",
    )
    assert resp.status_code == status.HTTP_200_OK
    assert not metron_reading_list_with_issues.reading_list_items.exists()


# The bulk routes don't clash with the per-item ones
@pytest.mark.parametrize(
    ("path", "url_name"),
    [
        ("items/remove/", "reading_list-remove-items"),
        ("items/12/remove/", "reading_list-remove-item"),
        ("items/update/", "reading_list-update-items"),
        ("items/12/update/", "reading_list-update-item"),
        ("items/order/", "reading_list-set-order"),
    ],
)
def test_bulk_and_per_item_routes_are_distinct(path, url_name):
    assert resolve(f"/api/reading_list/1/{path}").url_name == url_name


def test_delete_on_bulk_remove_route_not_allowed(api_client, reading_list_with_issues):
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.delete(remove_items_url(reading_list_with_issues))
    assert resp.status_code == status.HTTP_405_METHOD_NOT_ALLOWED
    assert ReadingList.objects.get(pk=reading_list_with_issues.pk).reading_list_items.count() == 3

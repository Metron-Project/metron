"""Tests for adding, moving and removing reading list items through the API."""

import pytest
from django.urls import reverse
from rest_framework import status

from reading_lists.models import ReadingListItem
from tests.reading_lists.api_helpers import (
    add_items_url,
    item_issue_ids,
    remove_item_url,
    update_item_url,
)


# Add items
def test_add_items_in_given_order(
    api_client,
    public_reading_list,
    reading_list_issue_1,
    reading_list_issue_2,
    reading_list_issue_3,
):
    api_client.force_authenticate(user=public_reading_list.user)
    issue_ids = [reading_list_issue_3.pk, reading_list_issue_1.pk, reading_list_issue_2.pk]
    resp = api_client.post(
        add_items_url(public_reading_list), {"issue_ids": issue_ids}, format="json"
    )
    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.data["added_count"] == 3
    assert resp.data["skipped_issue_ids"] == []
    assert [item["issue"]["id"] for item in resp.data["items"]] == issue_ids
    assert [item["order"] for item in resp.data["items"]] == [1, 2, 3]
    assert item_issue_ids(public_reading_list) == issue_ids


def test_add_items_skips_existing_and_appends(
    api_client, reading_list_with_issues, reading_list_issue_1, series_with_multiple_issues
):
    _series, issues = series_with_multiple_issues
    api_client.force_authenticate(user=reading_list_with_issues.user)
    issue_ids = [issues[0].pk, reading_list_issue_1.pk, issues[1].pk]
    resp = api_client.post(
        add_items_url(reading_list_with_issues), {"issue_ids": issue_ids}, format="json"
    )
    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.data["added_count"] == 2
    assert resp.data["skipped_issue_ids"] == [reading_list_issue_1.pk]
    assert [item["order"] for item in resp.data["items"]] == [4, 5]
    assert item_issue_ids(reading_list_with_issues)[-2:] == [issues[0].pk, issues[1].pk]


def test_add_items_at_beginning(api_client, reading_list_with_issues, series_with_multiple_issues):
    _series, issues = series_with_multiple_issues
    api_client.force_authenticate(user=reading_list_with_issues.user)
    before = item_issue_ids(reading_list_with_issues)
    resp = api_client.post(
        add_items_url(reading_list_with_issues),
        {"issue_ids": [issues[0].pk, issues[1].pk], "position": "beginning"},
        format="json",
    )
    assert resp.status_code == status.HTTP_201_CREATED
    assert item_issue_ids(reading_list_with_issues) == [issues[0].pk, issues[1].pk, *before]


def test_add_items_all_existing_returns_200(
    api_client, reading_list_with_issues, reading_list_issue_1
):
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.post(
        add_items_url(reading_list_with_issues),
        {"issue_ids": [reading_list_issue_1.pk]},
        format="json",
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["added_count"] == 0
    assert resp.data["items"] == []


def test_add_items_deduplicates_ids(api_client, public_reading_list, reading_list_issue_1):
    api_client.force_authenticate(user=public_reading_list.user)
    resp = api_client.post(
        add_items_url(public_reading_list),
        {"issue_ids": [reading_list_issue_1.pk, reading_list_issue_1.pk]},
        format="json",
    )
    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.data["added_count"] == 1


def test_add_items_bumps_modified(
    api_client, reading_list_with_issues, series_with_multiple_issues
):
    _series, issues = series_with_multiple_issues
    before = reading_list_with_issues.modified
    api_client.force_authenticate(user=reading_list_with_issues.user)
    api_client.post(
        add_items_url(reading_list_with_issues), {"issue_ids": [issues[0].pk]}, format="json"
    )
    reading_list_with_issues.refresh_from_db()
    assert reading_list_with_issues.modified > before


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"issue_ids": []},
        {"issue_ids": ["abc"]},
        {"issue_ids": [999999]},
        {"issue_ids": [1], "position": "middle"},
    ],
)
def test_add_items_invalid_payload(api_client, public_reading_list, payload):
    api_client.force_authenticate(user=public_reading_list.user)
    resp = api_client.post(add_items_url(public_reading_list), payload, format="json")
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert not public_reading_list.reading_list_items.exists()


def test_add_items_unknown_id_names_it(api_client, public_reading_list, reading_list_issue_1):
    api_client.force_authenticate(user=public_reading_list.user)
    resp = api_client.post(
        add_items_url(public_reading_list),
        {"issue_ids": [reading_list_issue_1.pk, 999999]},
        format="json",
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert "999999" in str(resp.data["issue_ids"])
    assert not public_reading_list.reading_list_items.exists()


def test_add_items_non_owner_forbidden(
    api_client, other_user, public_reading_list, reading_list_issue_1
):
    api_client.force_authenticate(user=other_user)
    resp = api_client.post(
        add_items_url(public_reading_list),
        {"issue_ids": [reading_list_issue_1.pk]},
        format="json",
    )
    assert resp.status_code == status.HTTP_403_FORBIDDEN
    assert not public_reading_list.reading_list_items.exists()


def test_editor_group_can_add_to_metron_list(
    api_client, reading_list_editor_user, metron_reading_list, reading_list_issue_1
):
    api_client.force_authenticate(user=reading_list_editor_user)
    resp = api_client.post(
        add_items_url(metron_reading_list),
        {"issue_ids": [reading_list_issue_1.pk]},
        format="json",
    )
    assert resp.status_code == status.HTTP_201_CREATED


# Update item
def test_move_item_down(api_client, reading_list_with_issues, reading_list_item):
    api_client.force_authenticate(user=reading_list_with_issues.user)
    before = item_issue_ids(reading_list_with_issues)
    resp = api_client.patch(
        update_item_url(reading_list_with_issues, reading_list_item), {"order": 3}, format="json"
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["order"] == 3
    assert item_issue_ids(reading_list_with_issues) == [before[1], before[2], before[0]]


def test_move_item_up(api_client, reading_list_with_issues):
    last = reading_list_with_issues.reading_list_items.get(order=3)
    api_client.force_authenticate(user=reading_list_with_issues.user)
    before = item_issue_ids(reading_list_with_issues)
    resp = api_client.patch(
        update_item_url(reading_list_with_issues, last), {"order": 1}, format="json"
    )
    assert resp.status_code == status.HTTP_200_OK
    assert item_issue_ids(reading_list_with_issues) == [before[2], before[0], before[1]]
    orders = list(
        reading_list_with_issues.reading_list_items.order_by("order").values_list(
            "order", flat=True
        )
    )
    assert orders == [1, 2, 3]


def test_move_item_past_end_goes_last(api_client, reading_list_with_issues, reading_list_item):
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.patch(
        update_item_url(reading_list_with_issues, reading_list_item), {"order": 99}, format="json"
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["order"] == 3


def test_update_item_issue_type(api_client, reading_list_with_issues, reading_list_item):
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.patch(
        update_item_url(reading_list_with_issues, reading_list_item),
        {"issue_type": "TIE_IN"},
        format="json",
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["issue_type"] == "Tie-In"
    reading_list_item.refresh_from_db()
    assert reading_list_item.issue_type == ReadingListItem.IssueType.TIE_IN
    assert reading_list_item.order == 1


@pytest.mark.parametrize("payload", [{}, {"order": 0}, {"issue_type": "BOGUS"}])
def test_update_item_invalid_payload(
    api_client, reading_list_with_issues, reading_list_item, payload
):
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.patch(
        update_item_url(reading_list_with_issues, reading_list_item), payload, format="json"
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST


def test_update_item_from_other_list_404(
    api_client, public_reading_list, reading_list_with_issues, reading_list_item
):
    # Both lists belong to the same user, but the item isn't on public_reading_list.
    api_client.force_authenticate(user=public_reading_list.user)
    resp = api_client.patch(
        update_item_url(public_reading_list, reading_list_item), {"order": 2}, format="json"
    )
    assert resp.status_code == status.HTTP_404_NOT_FOUND


def test_update_item_non_owner_forbidden(
    api_client, other_user, reading_list_with_issues, reading_list_item
):
    api_client.force_authenticate(user=other_user)
    resp = api_client.patch(
        update_item_url(reading_list_with_issues, reading_list_item), {"order": 3}, format="json"
    )
    assert resp.status_code == status.HTTP_403_FORBIDDEN
    reading_list_item.refresh_from_db()
    assert reading_list_item.order == 1


# Remove item
def test_remove_item(api_client, reading_list_with_issues, reading_list_item):
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.delete(remove_item_url(reading_list_with_issues, reading_list_item))
    assert resp.status_code == status.HTTP_204_NO_CONTENT
    assert not ReadingListItem.objects.filter(pk=reading_list_item.pk).exists()


def test_remove_item_from_other_list_404(
    api_client, public_reading_list, reading_list_with_issues, reading_list_item
):
    api_client.force_authenticate(user=public_reading_list.user)
    resp = api_client.delete(remove_item_url(public_reading_list, reading_list_item))
    assert resp.status_code == status.HTTP_404_NOT_FOUND
    assert ReadingListItem.objects.filter(pk=reading_list_item.pk).exists()


def test_remove_item_non_owner_forbidden(
    api_client, other_user, reading_list_with_issues, reading_list_item
):
    api_client.force_authenticate(user=other_user)
    resp = api_client.delete(remove_item_url(reading_list_with_issues, reading_list_item))
    assert resp.status_code == status.HTTP_403_FORBIDDEN
    assert ReadingListItem.objects.filter(pk=reading_list_item.pk).exists()


# Item labels
def test_update_item_accepts_issue_type_label(
    api_client, reading_list_with_issues, reading_list_item
):
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.patch(
        update_item_url(reading_list_with_issues, reading_list_item),
        {"issue_type": "Tie-In"},
        format="json",
    )
    assert resp.status_code == status.HTTP_200_OK
    reading_list_item.refresh_from_db()
    assert reading_list_item.issue_type == ReadingListItem.IssueType.TIE_IN


def test_update_item_can_clear_issue_type(api_client, reading_list_with_issues, reading_list_item):
    reading_list_item.issue_type = ReadingListItem.IssueType.CORE
    reading_list_item.save()
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.patch(
        update_item_url(reading_list_with_issues, reading_list_item),
        {"issue_type": ""},
        format="json",
    )
    assert resp.status_code == status.HTTP_200_OK
    reading_list_item.refresh_from_db()
    assert reading_list_item.issue_type == ""


# Visibility for 'reading list editor' members matches the site for reads and writes
def test_editor_group_can_read_metron_private_list_items(
    api_client, reading_list_editor_user, metron_private_reading_list, reading_list_issue_1
):
    api_client.force_authenticate(user=reading_list_editor_user)
    added = api_client.post(
        add_items_url(metron_private_reading_list),
        {"issue_ids": [reading_list_issue_1.pk]},
        format="json",
    )
    assert added.status_code == status.HTTP_201_CREATED
    resp = api_client.get(
        reverse("api:reading_list-items", kwargs={"pk": metron_private_reading_list.pk})
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 1


# Removing renumbers, so order stays a position
def test_remove_item_renumbers_remaining(api_client, reading_list_with_issues, reading_list_item):
    api_client.force_authenticate(user=reading_list_with_issues.user)
    api_client.delete(remove_item_url(reading_list_with_issues, reading_list_item))
    orders = list(
        reading_list_with_issues.reading_list_items.order_by("order").values_list(
            "order", flat=True
        )
    )
    assert orders == [1, 2]


def test_update_item_accepts_lowercase_code(
    api_client, reading_list_with_issues, reading_list_item
):
    api_client.force_authenticate(user=reading_list_with_issues.user)
    resp = api_client.patch(
        update_item_url(reading_list_with_issues, reading_list_item),
        {"issue_type": "tie_in"},
        format="json",
    )
    assert resp.status_code == status.HTTP_200_OK
    reading_list_item.refresh_from_db()
    assert reading_list_item.issue_type == ReadingListItem.IssueType.TIE_IN


def test_add_items_ignores_list_filters_in_query_string(
    api_client, private_reading_list, reading_list_issue_1
):
    api_client.force_authenticate(user=private_reading_list.user)
    resp = api_client.post(
        add_items_url(private_reading_list) + "?is_private=false",
        {"issue_ids": [reading_list_issue_1.pk]},
        format="json",
    )
    assert resp.status_code == status.HTTP_201_CREATED

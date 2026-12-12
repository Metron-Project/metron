"""Tests for the Reading List API's write endpoints."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework import status

from api.v1_0.serializers import ReadingListWriteSerializer
from reading_lists.models import ReadingList, ReadingListItem


def detail_url(reading_list):
    return reverse("api:reading_list-detail", kwargs={"pk": reading_list.pk})


def add_items_url(reading_list):
    return reverse("api:reading_list-add-items", kwargs={"pk": reading_list.pk})


def update_item_url(reading_list, item):
    return reverse(
        "api:reading_list-update-item", kwargs={"pk": reading_list.pk, "item_pk": item.pk}
    )


def remove_item_url(reading_list, item):
    return reverse(
        "api:reading_list-remove-item", kwargs={"pk": reading_list.pk, "item_pk": item.pk}
    )


def item_issue_ids(reading_list):
    return list(
        reading_list.reading_list_items.order_by("order").values_list("issue_id", flat=True)
    )


# Create
def test_create_requires_auth(api_client):
    resp = api_client.post(reverse("api:reading_list-list"), {"name": "New List"})
    assert resp.status_code == status.HTTP_401_UNAUTHORIZED


def test_create_reading_list(api_client, reading_list_user):
    api_client.force_authenticate(user=reading_list_user)
    data = {
        "name": "Crossover Order",
        "desc": "Every tie-in",
        "list_type": "STORY",
        "is_private": True,
    }
    resp = api_client.post(reverse("api:reading_list-list"), data, format="json")
    assert resp.status_code == status.HTTP_201_CREATED
    reading_list = ReadingList.objects.get(pk=resp.data["id"])
    assert reading_list.user == reading_list_user
    assert reading_list.list_type == ReadingList.ListType.STORY
    assert reading_list.is_private is True
    assert reading_list.slug
    # The response is the full detail representation.
    assert resp.data["list_type"] == "Story"
    assert resp.data["user"]["id"] == reading_list_user.pk
    assert resp.data["rating_count"] == 0
    assert "items_url" in resp.data


def test_create_ignores_attribution_for_non_staff(api_client, reading_list_user):
    api_client.force_authenticate(user=reading_list_user)
    data = {
        "name": "Sourced List",
        "attribution_source": "CBRO",
        "attribution_url": "https://example.com/order",
    }
    resp = api_client.post(reverse("api:reading_list-list"), data, format="json")
    assert resp.status_code == status.HTTP_201_CREATED
    reading_list = ReadingList.objects.get(pk=resp.data["id"])
    assert reading_list.attribution_source == ""
    assert reading_list.attribution_url == ""


def test_staff_can_set_attribution(api_client, admin_user):
    api_client.force_authenticate(user=admin_user)
    data = {
        "name": "Sourced List",
        "attribution_source": "CBRO",
        "attribution_url": "https://example.com/order",
    }
    resp = api_client.post(reverse("api:reading_list-list"), data, format="json")
    assert resp.status_code == status.HTTP_201_CREATED
    reading_list = ReadingList.objects.get(pk=resp.data["id"])
    assert reading_list.attribution_source == ReadingList.AttributionSource.CBRO
    assert reading_list.attribution_url == "https://example.com/order"


def test_create_duplicate_name_rejected(api_client, public_reading_list):
    api_client.force_authenticate(user=public_reading_list.user)
    resp = api_client.post(
        reverse("api:reading_list-list"), {"name": public_reading_list.name}, format="json"
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert "name" in resp.data


def test_create_same_name_as_other_users_list(
    api_client, reading_list_user, other_user_reading_list
):
    api_client.force_authenticate(user=reading_list_user)
    resp = api_client.post(
        reverse("api:reading_list-list"), {"name": other_user_reading_list.name}, format="json"
    )
    assert resp.status_code == status.HTTP_201_CREATED


def test_create_invalid_list_type(api_client, reading_list_user):
    api_client.force_authenticate(user=reading_list_user)
    resp = api_client.post(
        reverse("api:reading_list-list"), {"name": "List", "list_type": "BOGUS"}, format="json"
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert "list_type" in resp.data


# Update / delete
def test_owner_can_patch(api_client, public_reading_list):
    api_client.force_authenticate(user=public_reading_list.user)
    resp = api_client.patch(
        detail_url(public_reading_list), {"name": "Renamed", "is_private": True}, format="json"
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["name"] == "Renamed"
    public_reading_list.refresh_from_db()
    assert public_reading_list.name == "Renamed"
    assert public_reading_list.is_private is True


def test_patch_rename_to_existing_name_rejected(
    api_client, public_reading_list, private_reading_list
):
    api_client.force_authenticate(user=public_reading_list.user)
    resp = api_client.patch(
        detail_url(public_reading_list), {"name": private_reading_list.name}, format="json"
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST


def test_patch_keeping_own_name_allowed(api_client, public_reading_list):
    api_client.force_authenticate(user=public_reading_list.user)
    resp = api_client.patch(
        detail_url(public_reading_list), {"name": public_reading_list.name}, format="json"
    )
    assert resp.status_code == status.HTTP_200_OK


def test_non_owner_cannot_patch_public_list(api_client, other_user, public_reading_list):
    api_client.force_authenticate(user=other_user)
    resp = api_client.patch(detail_url(public_reading_list), {"name": "Hijack"}, format="json")
    assert resp.status_code == status.HTTP_403_FORBIDDEN


def test_non_owner_cannot_see_private_list_to_patch(api_client, other_user, private_reading_list):
    api_client.force_authenticate(user=other_user)
    resp = api_client.patch(detail_url(private_reading_list), {"name": "Hijack"}, format="json")
    assert resp.status_code == status.HTTP_404_NOT_FOUND


def test_staff_cannot_edit_other_users_list(api_client, admin_user, public_reading_list):
    api_client.force_authenticate(user=admin_user)
    resp = api_client.patch(detail_url(public_reading_list), {"name": "Hijack"}, format="json")
    assert resp.status_code == status.HTTP_403_FORBIDDEN


def test_staff_can_edit_metron_list(api_client, admin_user, metron_reading_list):
    api_client.force_authenticate(user=admin_user)
    resp = api_client.patch(detail_url(metron_reading_list), {"desc": "Updated"}, format="json")
    assert resp.status_code == status.HTTP_200_OK
    metron_reading_list.refresh_from_db()
    assert metron_reading_list.desc == "Updated"


def test_editor_group_can_edit_metron_private_list(
    api_client, reading_list_editor_user, metron_private_reading_list
):
    api_client.force_authenticate(user=reading_list_editor_user)
    resp = api_client.patch(
        detail_url(metron_private_reading_list), {"desc": "Updated"}, format="json"
    )
    assert resp.status_code == status.HTTP_200_OK


def test_owner_can_delete(api_client, public_reading_list):
    api_client.force_authenticate(user=public_reading_list.user)
    resp = api_client.delete(detail_url(public_reading_list))
    assert resp.status_code == status.HTTP_204_NO_CONTENT
    assert not ReadingList.objects.filter(pk=public_reading_list.pk).exists()


def test_non_owner_cannot_delete(api_client, other_user, public_reading_list):
    api_client.force_authenticate(user=other_user)
    resp = api_client.delete(detail_url(public_reading_list))
    assert resp.status_code == status.HTTP_403_FORBIDDEN
    assert ReadingList.objects.filter(pk=public_reading_list.pk).exists()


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


# Labels accepted alongside codes, so values read from the API can be sent back
def test_create_accepts_list_type_label(api_client, reading_list_user):
    api_client.force_authenticate(user=reading_list_user)
    resp = api_client.post(
        reverse("api:reading_list-list"), {"name": "List", "list_type": "story"}, format="json"
    )
    assert resp.status_code == status.HTTP_201_CREATED
    assert ReadingList.objects.get(pk=resp.data["id"]).list_type == ReadingList.ListType.STORY


def test_put_back_detail_response_round_trips(api_client, admin_user):
    api_client.force_authenticate(user=admin_user)
    created = api_client.post(
        reverse("api:reading_list-list"),
        {"name": "List", "list_type": "STORY", "attribution_source": "CBRO"},
        format="json",
    ).data
    # The detail response carries display labels ("Story", "Comic Book Reading Orders").
    payload = {
        field: created[field]
        for field in ("name", "desc", "list_type", "is_private", "attribution_source")
    }
    resp = api_client.put(
        reverse("api:reading_list-detail", kwargs={"pk": created["id"]}), payload, format="json"
    )
    assert resp.status_code == status.HTTP_200_OK
    reading_list = ReadingList.objects.get(pk=created["id"])
    assert reading_list.list_type == ReadingList.ListType.STORY
    assert reading_list.attribution_source == ReadingList.AttributionSource.CBRO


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


def test_invalid_choice_lists_codes(api_client, reading_list_user):
    api_client.force_authenticate(user=reading_list_user)
    resp = api_client.post(
        reverse("api:reading_list-list"), {"name": "List", "list_type": "BOGUS"}, format="json"
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert "EVENT" in str(resp.data["list_type"])


# Duplicate names
def test_staff_can_reuse_name_with_other_source(api_client, admin_user):
    api_client.force_authenticate(user=admin_user)
    url = reverse("api:reading_list-list")
    first = api_client.post(url, {"name": "Event", "attribution_source": "CBRO"}, format="json")
    second = api_client.post(url, {"name": "Event", "attribution_source": "CMRO"}, format="json")
    assert first.status_code == status.HTTP_201_CREATED
    assert second.status_code == status.HTTP_201_CREATED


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
    assert "name" in resp.data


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
        lambda: api_client.delete(remove_item_url(reading_list_with_issues, reading_list_item)),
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


# Schema
def test_schema_documents_attribution_as_writable(api_client_with_credentials):
    resp = api_client_with_credentials.get("/api/schema/", {"format": "json"})
    assert resp.status_code == status.HTTP_200_OK
    schema = resp.json()
    request_schema = schema["components"]["schemas"]["ReadingListWrite"]
    assert "attribution_source" in request_schema["properties"]
    assert not request_schema["properties"]["attribution_url"].get("readOnly", False)

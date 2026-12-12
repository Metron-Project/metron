"""Tests for creating, editing and deleting reading lists through the API."""

import pytest
from django.urls import reverse
from rest_framework import status

from reading_lists.models import ReadingList
from tests.reading_lists.api_helpers import (
    detail_url,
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


# Schema
def test_schema_documents_attribution_as_writable(api_client_with_credentials):
    resp = api_client_with_credentials.get("/api/schema/", {"format": "json"})
    assert resp.status_code == status.HTTP_200_OK
    schema = resp.json()
    request_schema = schema["components"]["schemas"]["ReadingListWrite"]
    assert "attribution_source" in request_schema["properties"]
    assert not request_schema["properties"]["attribution_url"].get("readOnly", False)


# Labels are matched in every site language, whatever the request's language
def test_italian_label_accepted_in_english_request(api_client, reading_list_user):
    api_client.force_authenticate(user=reading_list_user)
    resp = api_client.post(
        reverse("api:reading_list-list"),
        {"name": "List", "list_type": "Storia"},
        format="json",
        HTTP_ACCEPT_LANGUAGE="en",
    )
    assert resp.status_code == status.HTTP_201_CREATED
    assert ReadingList.objects.get(pk=resp.data["id"]).list_type == ReadingList.ListType.STORY


def test_english_label_accepted_in_italian_request(api_client, reading_list_user):
    api_client.force_authenticate(user=reading_list_user)
    resp = api_client.post(
        reverse("api:reading_list-list"),
        {"name": "List", "list_type": "Story"},
        format="json",
        HTTP_ACCEPT_LANGUAGE="it",
    )
    assert resp.status_code == status.HTTP_201_CREATED
    assert ReadingList.objects.get(pk=resp.data["id"]).list_type == ReadingList.ListType.STORY


# Names that slugify to nothing
@pytest.mark.parametrize("name", ["!!!", "日本語"])
def test_create_name_without_ascii_slug(api_client, reading_list_user, name):
    api_client.force_authenticate(user=reading_list_user)
    resp = api_client.post(reverse("api:reading_list-list"), {"name": name}, format="json")
    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.data["slug"].startswith("readinglist")
    assert resp.data["resource_url"].endswith(f"/{resp.data['slug']}/")


# Codes are matched case-insensitively too
def test_lowercase_codes_accepted(api_client, admin_user):
    api_client.force_authenticate(user=admin_user)
    resp = api_client.post(
        reverse("api:reading_list-list"),
        {"name": "List", "list_type": "characters", "attribution_source": "cbro"},
        format="json",
    )
    assert resp.status_code == status.HTTP_201_CREATED
    reading_list = ReadingList.objects.get(pk=resp.data["id"])
    assert reading_list.list_type == ReadingList.ListType.CHARACTERS
    assert reading_list.attribution_source == ReadingList.AttributionSource.CBRO


# List filters don't apply to detail and write requests
def test_write_ignores_list_filters_in_query_string(api_client, private_reading_list):
    api_client.force_authenticate(user=private_reading_list.user)
    resp = api_client.patch(
        detail_url(private_reading_list) + "?is_private=false&name=nomatch",
        {"desc": "Edited"},
        format="json",
    )
    assert resp.status_code == status.HTTP_200_OK


def test_list_filters_still_apply_to_list(api_client, private_reading_list, public_reading_list):
    api_client.force_authenticate(user=private_reading_list.user)
    resp = api_client.get(reverse("api:reading_list-list"), {"is_private": "false"})
    assert resp.status_code == status.HTTP_200_OK
    names = {result["name"] for result in resp.data["results"]}
    assert public_reading_list.name in names
    assert private_reading_list.name not in names

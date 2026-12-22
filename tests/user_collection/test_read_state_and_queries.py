"""Tests for read-state syncing, ``modified`` bumps and per-page query counts."""

from datetime import UTC, datetime, timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from user_collection.models import CollectionItem, ReadDate
from user_collection.services import add_issues_to_collection

HTTP_200_OK = 200
HTTP_403_FORBIDDEN = 403

OLD_READ = datetime(2024, 1, 1, 12, 0, tzinfo=UTC)
NEW_READ = datetime(2024, 6, 15, 12, 0, tzinfo=UTC)


def _queries_on(captured, table):
    """Return the captured SQL statements that read from ``table``."""
    return [q["sql"] for q in captured.captured_queries if f'FROM "{table}"' in q["sql"]]


def _age(item):
    """Push ``item.modified`` into the past so a later bump is detectable."""
    past = timezone.now() - timedelta(days=1)
    CollectionItem.objects.filter(pk=item.pk).update(modified=past)
    item.refresh_from_db()
    return past


class TestAddReadDate:
    def test_older_read_does_not_replace_latest_date_read(self, collection_item):
        collection_item.add_read_date(NEW_READ)
        collection_item.add_read_date(OLD_READ)

        collection_item.refresh_from_db()
        assert collection_item.date_read == NEW_READ
        assert collection_item.get_read_count() == 2

    def test_newer_read_replaces_date_read(self, collection_item):
        collection_item.add_read_date(OLD_READ)
        collection_item.add_read_date(NEW_READ)

        collection_item.refresh_from_db()
        assert collection_item.date_read == NEW_READ

    def test_bumps_modified(self, collection_item):
        past = _age(collection_item)
        collection_item.add_read_date(NEW_READ)

        collection_item.refresh_from_db()
        assert collection_item.modified > past


class TestRemoveReadDate:
    def test_resyncs_to_latest_remaining_read(self, collection_item):
        collection_item.add_read_date(OLD_READ)
        collection_item.add_read_date(NEW_READ)

        collection_item.remove_read_date(collection_item.read_dates.get(read_date=NEW_READ))

        collection_item.refresh_from_db()
        assert collection_item.is_read is True
        assert collection_item.date_read == OLD_READ

    def test_removing_last_read_marks_unread(self, collection_item):
        collection_item.add_read_date(NEW_READ)

        collection_item.remove_read_date(collection_item.read_dates.get())

        collection_item.refresh_from_db()
        assert collection_item.is_read is False
        assert collection_item.date_read is None

    def test_bumps_modified(self, collection_item):
        collection_item.add_read_date(NEW_READ)
        past = _age(collection_item)

        collection_item.remove_read_date(collection_item.read_dates.get())

        collection_item.refresh_from_db()
        assert collection_item.modified > past


class TestAddReadDateView:
    @pytest.mark.filterwarnings("error::RuntimeWarning")
    def test_naive_iso_datetime_is_made_aware(
        self, client, collection_user, collection_item, test_password
    ):
        client.login(username=collection_user.username, password=test_password)
        url = reverse("user_collection:add_read_date", kwargs={"pk": collection_item.pk})

        resp = client.post(url, {"read_date": "2024-06-15T14:30:00"})

        assert resp.status_code == HTTP_200_OK
        read_date = collection_item.read_dates.get().read_date
        assert read_date == timezone.make_aware(datetime(2024, 6, 15, 14, 30))

    def test_aware_iso_datetime_keeps_its_offset(
        self, client, collection_user, collection_item, test_password
    ):
        client.login(username=collection_user.username, password=test_password)
        url = reverse("user_collection:add_read_date", kwargs={"pk": collection_item.pk})

        client.post(url, {"read_date": "2024-06-15T14:30:00+00:00"})

        assert collection_item.read_dates.get().read_date == datetime(
            2024, 6, 15, 14, 30, tzinfo=UTC
        )

    def test_partial_reads_read_dates_once(
        self, client, collection_user, collection_item, test_password
    ):
        collection_item.add_read_date(OLD_READ)
        collection_item.add_read_date(NEW_READ)
        client.login(username=collection_user.username, password=test_password)
        # The detail page renders the partial without writing read dates first.
        url = reverse("user_collection:detail", kwargs={"pk": collection_item.pk})

        with CaptureQueriesContext(connection) as captured:
            resp = client.get(url)

        assert resp.status_code == HTTP_200_OK
        assert "Read 2 times" in resp.content.decode()
        assert len(_queries_on(captured, "user_collection_readdate")) == 1


class TestRatingBumpsModified:
    def test_rate_view(self, client, collection_user, collection_item, test_password):
        past = _age(collection_item)
        client.login(username=collection_user.username, password=test_password)

        client.post(
            reverse("user_collection:rate", kwargs={"pk": collection_item.pk}), {"rating": "4"}
        )

        collection_item.refresh_from_db()
        assert collection_item.rating == 4
        assert collection_item.modified > past

    def test_scrobble_with_rating(self, api_client, collection_user, collection_item):
        past = _age(collection_item)
        api_client.force_authenticate(user=collection_user)

        resp = api_client.post(
            reverse("api:collection-scrobble"),
            {"issue_id": collection_item.issue_id, "rating": 5},
        )

        assert resp.status_code == status.HTTP_200_OK
        collection_item.refresh_from_db()
        assert collection_item.modified > past

    def test_backdated_scrobble_keeps_latest_date_read(
        self, api_client, collection_user, collection_item
    ):
        collection_item.add_read_date(NEW_READ)
        api_client.force_authenticate(user=collection_user)

        api_client.post(
            reverse("api:collection-scrobble"),
            {"issue_id": collection_item.issue_id, "date_read": OLD_READ.isoformat()},
        )

        collection_item.refresh_from_db()
        assert collection_item.date_read == NEW_READ
        assert collection_item.get_read_count() == 2


class TestOwnedItemViews:
    def test_detail_view_loads_item_once(
        self, client, collection_user, collection_item, test_password
    ):
        client.login(username=collection_user.username, password=test_password)

        with CaptureQueriesContext(connection) as captured:
            resp = client.get(reverse("user_collection:detail", kwargs={"pk": collection_item.pk}))

        assert resp.status_code == HTTP_200_OK
        assert len(_queries_on(captured, "user_collection_collectionitem")) == 1

    def test_update_view_still_forbids_other_users(
        self, client, other_collection_user, collection_item, test_password
    ):
        client.login(username=other_collection_user.username, password=test_password)

        resp = client.get(reverse("user_collection:update", kwargs={"pk": collection_item.pk}))

        assert resp.status_code == HTTP_403_FORBIDDEN


class TestMissingIssuesList:
    def test_series_query_not_repeated_for_count(
        self, client, collection_user, collection_item, collection_issue_2, test_password
    ):
        client.login(username=collection_user.username, password=test_password)

        with CaptureQueriesContext(connection) as captured:
            resp = client.get(reverse("user_collection:missing-list"))

        assert resp.status_code == HTTP_200_OK
        assert resp.context["page_obj"].paginator.count == 1
        # One query for the paginator's count, one for the page itself.
        assert len(_queries_on(captured, "comicsdb_series")) == 2


class TestAdminChangelists:
    def _changelist_queries(self, client, url_name):
        with CaptureQueriesContext(connection) as captured:
            resp = client.get(reverse(url_name))
        assert resp.status_code == HTTP_200_OK
        return len(captured)

    def test_query_count_does_not_grow_with_rows(
        self, client, create_user, collection_user, collection_item, create_collection_issue
    ):
        admin_user = create_user(is_superuser=True, is_staff=True)
        client.force_login(admin_user)
        collection_item.add_read_date(OLD_READ)
        url_names = (
            "admin:user_collection_collectionitem_changelist",
            "admin:user_collection_readdate_changelist",
        )
        before = {name: self._changelist_queries(client, name) for name in url_names}

        for number in ("10", "11", "12"):
            item = CollectionItem.objects.create(
                user=create_user(), issue=create_collection_issue(number)
            )
            ReadDate.objects.create(collection_item=item, read_date=NEW_READ)

        after = {name: self._changelist_queries(client, name) for name in url_names}
        assert after == before


class TestMissingIssuesDetail:
    def test_counts_come_with_the_series_query(
        self, client, collection_user, collection_item, collection_issue_2, test_password
    ):
        client.login(username=collection_user.username, password=test_password)
        url = reverse(
            "user_collection:missing-detail",
            kwargs={"series_id": collection_item.issue.series_id},
        )

        with CaptureQueriesContext(connection) as captured:
            resp = client.get(url)

        assert resp.status_code == HTTP_200_OK
        assert (resp.context["total_issues"], resp.context["owned_issues"]) == (2, 1)
        assert resp.context["missing_count"] == 1
        assert resp.context["completion_percentage"] == 50.0
        # Only the paginator's count; the totals are computed in the series query. (The
        # navbar's unread notification count isn't the page's.)
        top_level_counts = [
            q
            for q in captured.captured_queries
            if q["sql"].startswith("SELECT COUNT(*)")
            and "notifications_notification" not in q["sql"]
        ]
        assert len(top_level_counts) == 1

    def test_unknown_series_is_404(self, client, collection_user, test_password):
        client.login(username=collection_user.username, password=test_password)

        resp = client.get(reverse("user_collection:missing-detail", kwargs={"series_id": 999999}))

        assert resp.status_code == 404


def test_api_missing_issues_non_numeric_series_is_404(api_client, collection_user):
    api_client.force_authenticate(user=collection_user)

    resp = api_client.get("/api/collection/missing_issues/abc/")

    assert resp.status_code == status.HTTP_404_NOT_FOUND


class TestNoDefaultOrdering:
    def test_api_list_orders_by_series_then_cover_date(
        self, api_client, collection_user, collection_issue_1, collection_issue_2
    ):
        # Created newest first, so the order can't come from insertion.
        later = CollectionItem.objects.create(user=collection_user, issue=collection_issue_2)
        earlier = CollectionItem.objects.create(user=collection_user, issue=collection_issue_1)
        api_client.force_authenticate(user=collection_user)

        resp = api_client.get(reverse("api:collection-list"))

        assert [row["id"] for row in resp.data["results"]] == [earlier.pk, later.pk]

    def test_add_issues_check_does_not_join_series(
        self, collection_user, collection_item, collection_issue_2
    ):
        with CaptureQueriesContext(connection) as captured:
            add_issues_to_collection(
                collection_user,
                [collection_item.issue, collection_issue_2],
                book_format=CollectionItem.BookFormat.PRINT,
            )

        existing_check = _queries_on(captured, "user_collection_collectionitem")
        assert len(existing_check) == 1
        assert "comicsdb_series" not in existing_check[0]
        assert "ORDER BY" not in existing_check[0]

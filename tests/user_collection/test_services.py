"""Tests for user_collection.services."""

from comicsdb.models.series import Series
from user_collection.models import CollectionItem
from user_collection.services import (
    add_issues_to_collection,
    missing_issues_in_series,
    series_with_missing_issues,
    with_issue_counts,
)


def test_add_issues_creates_items_with_format_and_read_flag(
    collection_user, collection_issue_1, collection_issue_2
):
    added, skipped = add_issues_to_collection(
        collection_user,
        [collection_issue_1, collection_issue_2],
        book_format=CollectionItem.BookFormat.DIGITAL,
        mark_as_read=True,
    )

    assert (added, skipped) == (2, 0)
    items = CollectionItem.objects.filter(user=collection_user)
    assert {i.issue_id for i in items} == {collection_issue_1.id, collection_issue_2.id}
    assert all(i.quantity == 1 for i in items)
    assert all(i.book_format == CollectionItem.BookFormat.DIGITAL for i in items)
    assert all(i.is_read for i in items)


def test_add_issues_skips_issues_already_collected(
    collection_user, collection_issue_1, collection_issue_2
):
    existing = CollectionItem.objects.create(
        user=collection_user, issue=collection_issue_1, quantity=3
    )

    added, skipped = add_issues_to_collection(
        collection_user,
        [collection_issue_1, collection_issue_2],
        book_format=CollectionItem.BookFormat.PRINT,
    )

    assert (added, skipped) == (1, 1)
    existing.refresh_from_db()
    assert existing.quantity == 3
    assert CollectionItem.objects.filter(user=collection_user).count() == 2


def test_add_issues_ignores_other_users_collections(
    collection_user, other_collection_user, collection_issue_1
):
    CollectionItem.objects.create(user=other_collection_user, issue=collection_issue_1)

    added, skipped = add_issues_to_collection(
        collection_user, [collection_issue_1], book_format=CollectionItem.BookFormat.PRINT
    )

    assert (added, skipped) == (1, 0)


def test_add_issues_with_nothing_to_add_runs_one_query(
    collection_user, collection_issue_1, django_assert_num_queries
):
    CollectionItem.objects.create(user=collection_user, issue=collection_issue_1)

    with django_assert_num_queries(1):
        result = add_issues_to_collection(
            collection_user, [collection_issue_1], book_format=CollectionItem.BookFormat.PRINT
        )

    assert result == (0, 1)


def _counts(series, user):
    annotated = with_issue_counts(Series.objects.filter(pk=series.pk), user).get()
    return annotated.total_issues, annotated.owned_issues, annotated.missing_count


def test_issue_counts_for_partly_owned_series(
    collection_user, collection_series, collection_item, collection_issue_2
):
    assert _counts(collection_series, collection_user) == (2, 1, 1)


def test_issue_counts_ignore_other_users_items(
    collection_user,
    other_collection_user,
    collection_series,
    collection_item,
    collection_issue_1,
    collection_issue_2,
):
    # Other users owning the same issues must neither inflate the total nor count as owned.
    CollectionItem.objects.create(user=other_collection_user, issue=collection_issue_1)
    CollectionItem.objects.create(user=other_collection_user, issue=collection_issue_2)

    assert _counts(collection_series, collection_user) == (2, 1, 1)


def test_issue_counts_are_zero_not_null(collection_user, collection_series):
    assert _counts(collection_series, collection_user) == (0, 0, 0)


def test_series_with_missing_issues_skips_unowned_and_complete_series(
    collection_user, collection_series, collection_item, create_user, single_issue_type
):
    editor = create_user()
    complete = Series.objects.create(
        name="Complete Series",
        slug="complete-series",
        publisher=collection_series.publisher,
        volume="1",
        year_began=2020,
        series_type=single_issue_type,
        edited_by=editor,
        created_by=editor,
    )
    complete_issue = complete.issues.create(
        number="1",
        slug="complete-series-1",
        cover_date=collection_item.issue.cover_date,
        edited_by=editor,
        created_by=editor,
    )
    CollectionItem.objects.create(user=collection_user, issue=complete_issue)
    collection_series.issues.create(
        number="99",
        slug="collection-series-99",
        cover_date=collection_item.issue.cover_date,
        edited_by=editor,
        created_by=editor,
    )
    Series.objects.create(
        name="Unowned Series",
        slug="unowned-series",
        publisher=collection_series.publisher,
        volume="1",
        year_began=2021,
        series_type=single_issue_type,
        edited_by=editor,
        created_by=editor,
    )

    result = list(series_with_missing_issues(collection_user))

    assert [s.pk for s in result] == [collection_series.pk]
    assert result[0].missing_count == 1


def test_missing_issues_in_series_excludes_only_the_users_own(
    collection_user, other_collection_user, collection_item, collection_issue_2
):
    CollectionItem.objects.create(user=other_collection_user, issue=collection_issue_2)

    missing = missing_issues_in_series(collection_user, collection_item.issue.series_id)

    assert list(missing) == [collection_issue_2]

"""Reverting live changesets."""

import re
from unittest.mock import patch

import pytest
from django.db import OperationalError, connection
from django.test.utils import CaptureQueriesContext
from simple_history.models import HistoricalRecords

from comicsdb.models import Character, Credits, Imprint, Issue, Series
from moderation import conf, diff, live, revert, review
from moderation.models import ChangeSet, ScoreEvent, Tier
from moderation.review import ReviewError, StaleReviewError, revert_changeset
from moderation.scoring import score_changes
from moderation.services import get_profile
from tests.moderation.helpers import changeset_for, deadlock, role_ids


def test_revert_restores_fields_m2m_and_children(
    big_edit, credited_issue, character, writer, artist, reviewer
):
    changed, deleted, new_creator = big_edit(character, writer, artist)
    changeset = changeset_for(credited_issue)
    accuracy_before = get_profile(changeset.contributor).accuracy

    warnings = revert_changeset(changeset, reviewer, seen_refs=len(changeset.history_refs))

    assert warnings == []
    issue = Issue.objects.get(pk=credited_issue.pk)
    assert issue.desc == ""
    assert not issue.characters.exists()
    assert issue.edited_by == reviewer
    assert role_ids(Credits.objects.get(pk=changed.pk)) == {writer.pk}
    recreated = Credits.objects.get(pk=deleted.pk)
    assert role_ids(recreated) == {writer.pk}
    assert not Credits.objects.filter(issue=issue, creator=new_creator).exists()

    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.REVERTED
    assert changeset.reviewer == reviewer
    assert get_profile(changeset.contributor).accuracy == accuracy_before - conf.get(
        "PENALTY_REJECTED"
    )
    assert ScoreEvent.objects.filter(changeset=changeset, reason=ScoreEvent.Reason.REVERTED)
    record = issue.history.first()
    assert record.history_user == reviewer
    assert record.history_change_reason == f"Reverted in review #{changeset.pk}"
    # The revert itself isn't queued for review.
    assert not ChangeSet.objects.filter(status=ChangeSet.Status.PENDING).exists()


def test_revert_deletes_created_objects(series, creator, reviewer, website_request):
    contributor = website_request.user
    issue = Issue.objects.create(
        series=series,
        number="99",
        cover_date="2020-01-01",
        edited_by=contributor,
        created_by=contributor,
    )
    Credits.objects.create(issue=issue, creator=creator)
    changeset = changeset_for(issue)
    # Series, number and cover date (the rest are left empty or at their defaults), and
    # the credit.
    assert score_changes(changeset) == 3 + 1

    revert_changeset(changeset, reviewer)

    assert not Issue.objects.filter(pk=issue.pk).exists()
    assert not Credits.objects.filter(issue_id=issue.pk).exists()
    deletion = Issue.history.filter(id=issue.pk, history_type="-").get()
    assert deletion.history_user == reviewer
    assert deletion.history_change_reason == f"Reverted in review #{changeset.pk}"


def test_revert_refused_on_conflict(issue, reviewer, create_user, website_request):
    issue.title = "Contributor's title"
    issue.save()
    changeset = changeset_for(issue)
    # Someone else changes the same field afterwards.
    issue._history_user = create_user(is_superuser=True)
    issue.title = "Someone else's title"
    issue.save()

    with pytest.raises(ReviewError, match="same fields"):
        revert_changeset(changeset, reviewer)

    issue.refresh_from_db()
    assert issue.title == "Someone else's title"
    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.PENDING
    assert not ScoreEvent.objects.exists()


def test_revert_keeps_later_edits_to_other_fields(issue, reviewer, create_user, website_request):
    issue.title = "Contributor's title"
    issue.save()
    changeset = changeset_for(issue)
    issue._history_user = create_user(is_superuser=True)
    issue.desc = "Someone else's description"
    issue.save()

    revert_changeset(changeset, reviewer)

    issue.refresh_from_db()
    assert issue.title == ""
    assert issue.desc == "Someone else's description"


def test_revert_restores_a_deleted_characters_links(character, issue, reviewer, website_request):
    website_request_user = website_request.user
    del HistoricalRecords.context.request  # Linking it isn't part of the change.
    issue.characters.add(character)
    HistoricalRecords.context.request = website_request
    character._history_user = website_request_user
    character_pk = character.pk

    character.delete()
    changeset = ChangeSet.objects.get(object_id=character_pk, content_type__model="character")

    revert_changeset(changeset, reviewer)

    restored = Character.objects.get(pk=character_pk)
    assert list(issue.characters.all()) == [restored]


def test_revert_recreates_a_deleted_creators_credits(
    issue, creator, writer, reviewer, website_request
):
    credit = Credits.objects.create(issue=issue, creator=creator)
    credit.role.add(writer)
    ChangeSet.objects.all().delete()
    creator_pk, credit_pk = creator.pk, credit.pk

    creator.delete()
    changeset = ChangeSet.objects.get()

    warnings = revert_changeset(changeset, reviewer)

    assert warnings == []  # Creators have nothing without history to lose.
    restored = Credits.objects.get(pk=credit_pk)
    assert restored.creator_id == creator_pk
    assert role_ids(restored) == {writer.pk}


def test_own_reprint_link_elsewhere_does_not_block_revert(issue, series, reviewer, website_request):
    user = website_request.user
    other = Issue.objects.create(
        series=series, number="2", cover_date=issue.cover_date, edited_by=user, created_by=user
    )
    ChangeSet.objects.all().delete()
    issue.desc = "Contributor's description"
    issue.save()
    issue_changeset = changeset_for(issue)
    # The contributor then links the other issue to this one, from the other issue.
    other.reprints.add(issue)

    revert_changeset(issue_changeset, reviewer)

    issue.refresh_from_db()
    assert issue.desc == ""
    assert list(issue.reprints.all()) == [other]


def test_revert_refused_when_deleting_would_remove_others_records(
    series, creator, reviewer, create_user, website_request
):
    user = website_request.user
    created = Issue.objects.create(
        series=series, number="7", cover_date="2020-01-01", edited_by=user, created_by=user
    )
    changeset = changeset_for(created)
    # A trusted editor adds a credit to the new issue (not part of the changeset).
    del HistoricalRecords.context.request
    Credits.objects.create(issue=created, creator=creator)
    HistoricalRecords.context.request = website_request

    with pytest.raises(ReviewError, match="would also delete"):
        revert_changeset(changeset, reviewer)

    assert Issue.objects.filter(pk=created.pk).exists()


def test_revert_of_a_deleted_issue_warns_about_untracked_records(issue, reviewer, website_request):
    issue_pk = issue.pk
    issue.delete()
    changeset = changeset_for(Issue(pk=issue_pk))

    warnings = revert_changeset(changeset, reviewer)

    assert Issue.objects.filter(pk=issue_pk).exists()
    assert len(warnings) == 1
    assert "collection items" in warnings[0]
    assert "reading list items" in warnings[0]


def test_edits_saved_in_between_are_not_the_contributors(issue, reviewer, user_at, website_request):
    contributor = website_request.user
    issue.title = "Contributor's title"
    issue.save()
    # Another T1 user changes the description between the contributor's saves...
    website_request.user = user_at(Tier.T1)
    issue.desc = "Someone else's description"
    issue.save()
    # ...and the contributor's next save carries it over unchanged.
    website_request.user = contributor
    issue.save()
    changeset = ChangeSet.objects.get(object_id=issue.pk, contributor=contributor)

    root = diff.object_changes(changeset)[0]
    assert [change.field for change in root.changes] == ["title"]
    assert not root.conflicted
    assert score_changes(changeset) == 1

    revert_changeset(changeset, reviewer)

    issue.refresh_from_db()
    assert issue.title == ""
    assert issue.desc == "Someone else's description"


def test_revert_refused_when_deleting_would_remove_others_links(issue, reviewer, website_request):
    created = Character.objects.create(
        name="New", slug="new", edited_by=website_request.user, created_by=website_request.user
    )
    changeset = changeset_for(created)
    # A trusted editor links an issue to it, which records history on the issue only.
    del HistoricalRecords.context.request
    issue.characters.add(created)
    HistoricalRecords.context.request = website_request

    with pytest.raises(ReviewError, match="links from issues"):
        revert_changeset(changeset, reviewer)

    assert list(issue.characters.all()) == [created]


def test_revert_refused_when_a_restored_reference_is_gone(
    issue, series, publisher, single_issue_type, reviewer, create_user, website_request
):
    user = create_user()
    del HistoricalRecords.context.request
    new_series = Series.objects.create(
        name="New Series",
        slug="new-series",
        publisher=publisher,
        volume="1",
        year_began=2010,
        series_type=single_issue_type,
        status=Series.Status.COMPLETED,
        edited_by=user,
        created_by=user,
    )
    HistoricalRecords.context.request = website_request
    issue.series = new_series
    issue.save()
    changeset = changeset_for(issue)
    # An admin then deletes the issue's old series, now empty.
    del HistoricalRecords.context.request
    series.delete()
    HistoricalRecords.context.request = website_request

    with pytest.raises(ReviewError, match="clash"):
        revert_changeset(changeset, reviewer)

    issue.refresh_from_db()
    assert issue.series == new_series
    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.PENDING


def test_revert_locks_every_changed_object_before_the_changeset(
    issue, series, reviewer, website_request
):
    user = website_request.user
    del HistoricalRecords.context.request
    other = Issue.objects.create(
        series=series, number="2", cover_date=issue.cover_date, edited_by=user, created_by=user
    )
    HistoricalRecords.context.request = website_request
    issue.reprints.add(other)  # Changes both issues.
    changeset = changeset_for(issue)

    with CaptureQueriesContext(connection) as queries:
        revert_changeset(changeset, reviewer)

    locks = [q["sql"] for q in queries if "FOR UPDATE" in q["sql"]]
    changeset_lock = next(i for i, sql in enumerate(locks) if "moderation_changeset" in sql)
    issue_locks = locks[:changeset_lock]
    locked_pks = {
        int(pk)
        for sql in issue_locks
        if '"comicsdb_issue"' in sql
        for found in re.findall(r"IN \(([\d, ]+)\)", sql)
        for pk in found.split(",")
    }
    assert {issue.pk, other.pk} <= locked_pks


def test_revert_reports_adeadlock_apart_from_a_clash(issue, reviewer, website_request):
    issue.title = "Contributor's title"
    issue.save()
    changeset = changeset_for(issue)

    with (
        patch.object(revert, "_undo", deadlock),
        pytest.raises(ReviewError, match="same moment"),
    ):
        revert_changeset(changeset, reviewer)

    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.PENDING
    assert not ScoreEvent.objects.exists()


def test_other_database_errors_are_not_lock_conflicts():
    error = OperationalError("connection lost")
    assert not revert.is_lock_conflict(error)


def test_a_refused_revert_locks_no_objects(issue, series, website_request):
    user = website_request.user
    del HistoricalRecords.context.request
    other = Issue.objects.create(
        series=series, number="2", cover_date=issue.cover_date, edited_by=user, created_by=user
    )
    HistoricalRecords.context.request = website_request
    issue.reprints.add(other)
    changeset = changeset_for(issue)

    with (
        CaptureQueriesContext(connection) as queries,
        pytest.raises(ReviewError, match="can't review"),
    ):
        revert_changeset(changeset, changeset.contributor)  # Their own change.

    assert not [q for q in queries if "FOR UPDATE" in q["sql"]]


def test_revert_locks_the_root_before_its_children(
    credited_issue, creator, artist, reviewer, website_request
):
    """In the order an edit writes them, so a revert can't deadlock with an edit."""
    Credits.objects.get(issue=credited_issue, creator=creator).role.set([artist])
    credited_issue.desc = "Wrong description"
    credited_issue.save()
    changeset = changeset_for(credited_issue)

    with CaptureQueriesContext(connection) as queries:
        revert_changeset(changeset, reviewer)

    locks = [q["sql"] for q in queries if "FOR UPDATE" in q["sql"]]
    tables = [re.search(r'FROM "(\w+)"', sql).group(1) for sql in locks]
    assert tables.index("comicsdb_issue") < tables.index("comicsdb_credits")


def test_revert_of_a_link_to_an_object_without_earlier_history(
    issue, series, reviewer, website_request
):
    """The other side's history begins with the link, which the root's side undoes."""
    user = website_request.user
    del HistoricalRecords.context.request
    other = Issue.objects.create(
        series=series, number="2", cover_date=issue.cover_date, edited_by=user, created_by=user
    )
    other.history.all().delete()  # As for data older than history.
    HistoricalRecords.context.request = website_request
    issue.reprints.add(other)

    revert_changeset(changeset_for(issue), reviewer)

    assert not issue.reprints.exists()
    assert not other.reprints.exists()


def test_revert_of_a_series_delete_brings_back_its_issues(
    series, issue, creator, writer, user_at, website_request
):
    Credits.objects.create(issue=issue, creator=creator).role.add(writer)
    ChangeSet.objects.all().delete()
    series_pk, issue_pk = series.pk, issue.pk
    series.delete()
    changeset = ChangeSet.objects.get()

    warnings = revert_changeset(changeset, user_at(Tier.T3))  # Series are high impact.

    restored = Issue.objects.get(pk=issue_pk)
    assert restored.series_id == series_pk
    assert list(restored.credits_set.values_list("creator", flat=True)) == [creator.pk]
    # The reviewer is told what couldn't come back with it.
    assert any(f"#{issue_pk} was recreated" in warning for warning in warnings)


@pytest.fixture
def imprint(publisher, website_request, monkeypatch):
    """An imprint the T1 contributor created, live: as before held changes existed, when
    Publisher, Series and Imprint edits were saved at once and reviewed afterwards.
    """
    monkeypatch.setattr(live, "QUEUED_MODES", live.QUEUED_DELETE_MODES)
    return Imprint.objects.create(
        name="Vertigo",
        slug="vertigo",
        publisher=publisher,
        edited_by=website_request.user,
        created_by=website_request.user,
    )


def test_revert_of_an_imprint_delete_warns_its_series_stay_unlinked(
    imprint, series, user_at, website_request
):
    del HistoricalRecords.context.request
    series.imprint = imprint
    series.save()
    HistoricalRecords.context.request = website_request
    ChangeSet.objects.all().delete()
    imprint_pk = imprint.pk
    imprint.delete()

    warnings = revert_changeset(ChangeSet.objects.get(), user_at(Tier.T3))

    assert Imprint.objects.filter(pk=imprint_pk).exists()
    assert any("series that were linked to it were unlinked" in w for w in warnings)


def test_revert_of_a_created_imprint_others_linked_series_to_is_refused(
    imprint, series, user_at, website_request
):
    changeset = changeset_for(imprint)
    # Another editor puts a series in the new imprint.
    del HistoricalRecords.context.request
    series.imprint = imprint
    series.save()
    HistoricalRecords.context.request = website_request

    with pytest.raises(ReviewError, match="links from series"):
        revert_changeset(changeset, user_at(Tier.T3))

    series.refresh_from_db()
    assert series.imprint == imprint


def test_revert_of_many_recreated_objects_warns_once_per_model(
    series, issue, create_user, user_at, website_request
):
    user = create_user()
    del HistoricalRecords.context.request
    for number in range(2, 4):
        Issue.objects.create(
            series=series,
            number=str(number),
            cover_date=issue.cover_date,
            edited_by=user,
            created_by=user,
        )
    HistoricalRecords.context.request = website_request
    ChangeSet.objects.all().delete()
    series.delete()

    warnings = revert_changeset(ChangeSet.objects.get(), user_at(Tier.T3))

    issue_warnings = [w for w in warnings if "issues were recreated" in w]
    assert len(issue_warnings) == 1
    assert issue_warnings[0].startswith("3 issues were recreated")
    assert not any("Issue #" in w for w in warnings)


def test_revert_is_stale_if_the_changeset_grew_while_locking(
    issue, series, reviewer, create_user, website_request
):
    user = create_user()
    del HistoricalRecords.context.request
    other = Issue.objects.create(
        series=series, number="2", cover_date=issue.cover_date, edited_by=user, created_by=user
    )
    HistoricalRecords.context.request = website_request
    issue.title = "Contributor's title"
    issue.save()
    changeset = changeset_for(issue)
    lock_objects = review._lock_objects

    def lock_then_edit(current):
        lock_objects(current)
        issue.reprints.add(other)  # An edit saved meanwhile, touching another object.

    with (
        patch.object(review, "_lock_objects", lock_then_edit),
        pytest.raises(StaleReviewError),
    ):
        revert_changeset(changeset, reviewer)  # No seen_refs, as a direct caller.

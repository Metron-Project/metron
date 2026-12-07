"""Approving live changesets, and the checks every review decision makes."""

from unittest.mock import patch

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from simple_history.models import HistoricalRecords

from comicsdb.models import Credits, Issue
from moderation import conf, diff, scoring
from moderation.models import ChangeSet, ScoreEvent
from moderation.review import ReviewError, approve, revert_changeset
from moderation.scoring import score_changes
from moderation.services import get_profile
from tests.moderation.helpers import changeset_for, deadlock


def test_approve_awards_points(big_edit, credited_issue, character, writer, artist, reviewer):
    big_edit(character, writer, artist)
    changeset = changeset_for(credited_issue)
    profile = get_profile(changeset.contributor)
    points_before = profile.points

    points = approve(changeset, reviewer, seen_refs=len(changeset.history_refs))

    # Two issue fields (desc, characters) and three credits (added, changed, deleted).
    assert points == 2 + 3
    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.APPROVED
    assert changeset.reviewer == reviewer
    assert changeset.points_awarded == points
    profile.refresh_from_db()
    assert profile.points == points_before + points
    event = ScoreEvent.objects.get(changeset=changeset, reason=ScoreEvent.Reason.APPROVED)
    assert event.points_delta == points


def test_approve_earns_accuracy_bonus(issue, reviewer, website_request):
    contributor = website_request.user
    profile = get_profile(contributor)
    # Still T1 (whose edits are reviewed), one point short of an accuracy bonus.
    profile.points = 1_000 + conf.get("ACCURACY_BONUS_EVERY") - 1
    profile.accuracy = 95
    profile.save()
    issue.title = "Better title"
    issue.save()

    approve(changeset_for(issue), reviewer)

    profile.refresh_from_db()
    assert profile.accuracy == 96
    assert ScoreEvent.objects.filter(reason=ScoreEvent.Reason.ACCURACY_BONUS).exists()


def test_decision_refused_when_changeset_grew(issue, reviewer, website_request):
    issue.title = "One"
    issue.save()
    changeset = changeset_for(issue)
    seen = len(changeset.history_refs)
    issue.title = "Two"
    issue.save()

    with pytest.raises(ReviewError, match="more changes"):
        approve(changeset, reviewer, seen_refs=seen)


def test_cannot_review_own_changes(issue, website_request):
    issue.title = "Mine"
    issue.save()
    changeset = changeset_for(issue)

    with pytest.raises(ReviewError):
        approve(changeset, website_request.user)


def test_cannot_review_twice(issue, reviewer, website_request):
    issue.title = "Once"
    issue.save()
    changeset = changeset_for(issue)
    approve(changeset, reviewer)

    with pytest.raises(ReviewError, match="already"):
        revert_changeset(changeset, reviewer)


def test_approving_no_net_change_records_nothing(issue, reviewer, website_request):
    original = issue.desc
    issue.desc = "Changed"
    issue.save()
    issue.desc = original
    issue.save()
    changeset = changeset_for(issue)

    assert approve(changeset, reviewer) == 0
    assert not ScoreEvent.objects.exists()
    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.APPROVED


def test_review_locks_only_the_changeset_row(issue, reviewer, website_request):
    issue.title = "Locked"
    issue.save()
    changeset = changeset_for(issue)

    with CaptureQueriesContext(connection) as queries:
        approve(changeset, reviewer)

    locks = [
        q["sql"] for q in queries if "moderation_changeset" in q["sql"] and "FOR UPDATE" in q["sql"]
    ]
    assert locks
    assert all('FOR UPDATE OF "moderation_changeset"' in sql for sql in locks)


def test_approving_a_large_changeset_stays_cheap(
    series, character, create_user, reviewer, website_request, django_assert_max_num_queries
):
    user = create_user()
    del HistoricalRecords.context.request
    for number in range(30):
        Issue.objects.create(
            series=series,
            number=str(number + 10),
            cover_date="2020-01-01",
            edited_by=user,
            created_by=user,
        ).characters.add(character)
    HistoricalRecords.context.request = website_request
    character.delete()
    changeset = ChangeSet.objects.get(content_type__model="character")

    with django_assert_max_num_queries(25):
        approve(changeset, reviewer)


def test_deleting_the_root_scores_one_change_whatever_it_cascades_to(
    issue, creator, other_creator, writer, reviewer, website_request
):
    del HistoricalRecords.context.request
    for credit_creator in (creator, other_creator):
        Credits.objects.create(issue=issue, creator=credit_creator).role.add(writer)
    HistoricalRecords.context.request = website_request
    issue_pk = issue.pk
    issue.delete()
    changeset = ChangeSet.objects.get(object_id=issue_pk, content_type__model="issue")
    assert len(diff.object_changes(changeset)) == 3  # The issue and its two credits.

    assert score_changes(changeset) == conf.get("POINTS_PER_FIELD")


def test_a_refused_approval_locks_no_objects(issue, website_request):
    issue.title = "Contributor's title"
    issue.save()
    changeset = changeset_for(issue)

    with (
        CaptureQueriesContext(connection) as queries,
        pytest.raises(ReviewError, match="can't review"),
    ):
        approve(changeset, changeset.contributor)  # Their own change.

    assert not [q for q in queries if "FOR UPDATE" in q["sql"]]


def test_approve_reports_a_lock_conflict(issue, reviewer, website_request):
    issue.title = "Contributor's title"
    issue.save()
    changeset = changeset_for(issue)

    with (
        patch.object(scoring, "award_points", deadlock),
        pytest.raises(ReviewError, match="same moment"),
    ):
        approve(changeset, reviewer)

    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.PENDING

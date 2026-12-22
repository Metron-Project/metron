"""The notifications review actions send (#713)."""

from unittest.mock import patch

import pytest

from moderation import files
from moderation.flags import file_flag, resolve
from moderation.models import ChangeSet, Flag, ScoreEvent, Tier
from moderation.notifications import Kind, message
from moderation.review import (
    _comment_recipients,
    add_comment,
    approve,
    reject,
    revert_changeset,
)
from moderation.scoring import award_points, penalize
from moderation.services import get_profile
from notifications.models import Notification
from tests.moderation.helpers import changeset_for, held_changeset


@pytest.fixture
def live_change(issue, website_request):
    """A T1 contributor's live edit of ``issue``, waiting for review."""
    issue.desc = "New description"
    issue.save()
    return changeset_for(issue)


def sent(**filters):
    return list(Notification.objects.filter(**filters).values_list("recipient", "kind", "actor"))


def test_approving_tells_the_contributor(live_change, reviewer):
    approve(live_change, reviewer)

    assert sent() == [(live_change.contributor_id, Kind.APPROVED, reviewer.pk)]


def test_approving_a_held_change_tells_the_contributor(submit_issue_edit, issue, t0_user, reviewer):
    submit_issue_edit(issue, desc="Held description")

    approve(held_changeset(), reviewer)

    assert sent() == [(t0_user.pk, Kind.APPROVED, reviewer.pk)]


def test_rejecting_tells_the_contributor_once(submit_issue_edit, issue, t0_user, reviewer):
    submit_issue_edit(issue, desc="Held description")

    reject(held_changeset(), reviewer, "Not what the publisher solicited.")

    # The rejection, not a comment notification as well.
    assert sent() == [(t0_user.pk, Kind.REJECTED, reviewer.pk)]


def test_reverting_tells_the_contributor(live_change, reviewer):
    revert_changeset(live_change, reviewer)

    assert sent(kind=Kind.REVERTED) == [(live_change.contributor_id, Kind.REVERTED, reviewer.pk)]


def test_a_comment_tells_the_contributor(live_change, reviewer):
    add_comment(live_change, reviewer, "Where is this from?")

    assert sent() == [(live_change.contributor_id, Kind.COMMENTED, reviewer.pk)]


def test_a_reply_tells_the_reviewer_who_commented(live_change, reviewer):
    contributor = live_change.contributor
    add_comment(live_change, reviewer, "Where is this from?")
    Notification.objects.all().delete()

    add_comment(live_change, contributor, "The solicitation.")

    # Not the contributor: it is their own reply.
    assert sent() == [(reviewer.pk, Kind.COMMENTED, contributor.pk)]


def test_a_first_comment_by_the_contributor_tells_nobody(live_change):
    add_comment(live_change, live_change.contributor, "Source: the solicitation.")

    assert sent() == []


def test_a_comment_on_a_decided_change_tells_its_reviewer(live_change, reviewer):
    approve(live_change, reviewer)
    Notification.objects.all().delete()
    live_change.refresh_from_db()

    # The reviewer never commented, but decided it.
    add_comment(live_change, live_change.contributor, "Thanks!")

    assert sent() == [(reviewer.pk, Kind.COMMENTED, live_change.contributor_id)]


def test_a_comment_tells_everyone_else_in_the_discussion_once(live_change, reviewer, user_at):
    contributor = live_change.contributor
    other_reviewer = user_at(Tier.T2)
    add_comment(live_change, reviewer, "Where is this from?")
    add_comment(live_change, reviewer, "And the date?")
    add_comment(live_change, other_reviewer, "The date looks right to me.")
    Notification.objects.all().delete()

    add_comment(live_change, contributor, "The solicitation, for both.")

    assert set(sent()) == {
        (reviewer.pk, Kind.COMMENTED, contributor.pk),
        (other_reviewer.pk, Kind.COMMENTED, contributor.pk),
    }
    assert len(sent()) == 2


def test_a_reviewer_who_can_no_longer_view_it_is_not_told(live_change, reviewer):
    add_comment(live_change, reviewer, "Where is this from?")
    Notification.objects.all().delete()
    profile = get_profile(reviewer)
    profile.points, profile.accuracy = 0, 100
    profile.save()

    add_comment(live_change, live_change.contributor, "The solicitation.")

    assert sent() == []


def test_a_comment_on_a_change_reverted_by_a_flag_tells_who_reverted_it(
    live_change, reviewer, user_at
):
    approve(live_change, reviewer)
    flag = file_flag(live_change, user_at(Tier.T1), Flag.Target.CHANGE, "Wrong")
    resolver = user_at(Tier.T3)
    resolve(flag, resolver, upheld=True, revert=True)
    Notification.objects.all().delete()
    live_change.refresh_from_db()

    add_comment(live_change, live_change.contributor, "Why was this reverted?")

    assert set(sent()) == {
        (reviewer.pk, Kind.COMMENTED, live_change.contributor_id),
        (resolver.pk, Kind.COMMENTED, live_change.contributor_id),
    }


def test_a_comment_on_a_stale_changeset_still_tells_who_decided_it(live_change, reviewer):
    stale = ChangeSet.objects.get(pk=live_change.pk)
    approve(live_change, reviewer)
    Notification.objects.all().delete()

    # Loaded before the decision: its reviewer isn't set on this instance.
    add_comment(stale, stale.contributor, "Thanks!")

    assert sent() == [(reviewer.pk, Kind.COMMENTED, stale.contributor_id)]


def test_an_inactive_account_is_not_told(live_change, reviewer):
    add_comment(live_change, reviewer, "Where is this from?")
    Notification.objects.all().delete()
    reviewer.is_active = False
    reviewer.save()

    add_comment(live_change, live_change.contributor, "The solicitation.")

    assert sent() == []


def test_finding_recipients_takes_the_same_queries_however_many(
    live_change, reviewer, user_at, django_assert_max_num_queries
):
    for _ in range(3):
        add_comment(live_change, user_at(Tier.T2), "Looks fine.")
    add_comment(live_change, reviewer, "Agreed.")
    contributor = live_change.contributor

    # The changeset's ids, its commenters, and the users with their scores.
    with django_assert_max_num_queries(3):
        recipients = _comment_recipients(live_change, contributor)

    assert len(recipients) == 4


def test_a_rejection_with_a_discussion_sends_only_the_rejection(
    submit_issue_edit, issue, t0_user, reviewer
):
    submit_issue_edit(issue, desc="Held description")
    changeset = held_changeset()
    add_comment(changeset, t0_user, "From the solicitation.")
    Notification.objects.all().delete()

    reject(changeset, reviewer, "Not what the publisher solicited.")

    assert sent() == [(t0_user.pk, Kind.REJECTED, reviewer.pk)]


def test_a_failed_decision_sends_nothing(live_change, reviewer):
    # Fails after the changeset is closed, so its notification is rolled back with it.
    with (
        patch.object(files, "cleanup", side_effect=RuntimeError("storage down")),
        pytest.raises(RuntimeError),
    ):
        approve(live_change, reviewer)

    assert not Notification.objects.exists()


@pytest.fixture
def approved_change(live_change, reviewer):
    approve(live_change, reviewer)
    Notification.objects.all().delete()
    live_change.refresh_from_db()
    return live_change


def test_flagging_a_change_tells_the_contributor(approved_change, user_at):
    reporter = user_at(Tier.T1)

    file_flag(approved_change, reporter, Flag.Target.CHANGE, "Wrong description")

    assert sent() == [(approved_change.contributor_id, Kind.CHANGE_FLAGGED, reporter.pk)]


def test_flagging_a_decision_tells_the_reviewer(approved_change, reviewer, user_at):
    reporter = user_at(Tier.T1)

    file_flag(approved_change, reporter, Flag.Target.DECISION, "Shouldn't be approved")

    assert sent() == [(reviewer.pk, Kind.DECISION_FLAGGED, reporter.pk)]


def test_upholding_with_revert_tells_the_contributor_and_demotes(approved_change, user_at):
    flag = file_flag(approved_change, user_at(Tier.T1), Flag.Target.CHANGE, "Wrong")
    Notification.objects.all().delete()
    resolver = user_at(Tier.T3)

    resolve(flag, resolver, upheld=True, revert=True)

    contributor = approved_change.contributor_id
    # A T1 at the minimum accuracy, so the penalty demotes them.
    assert set(sent()) == {
        (contributor, Kind.REVERTED, resolver.pk),
        (contributor, Kind.DEMOTED, None),
        (contributor, Kind.FLAG_UPHELD, resolver.pk),
    }
    assert Notification.objects.get(kind=Kind.DEMOTED).data == {"tier": Tier.T0}


def test_earning_a_tier_is_a_promotion(moderation_on, create_user):
    user = create_user()

    award_points(user, 1_000)

    [notification] = Notification.objects.filter(recipient=user)
    assert (notification.kind, notification.data) == (Kind.PROMOTED, {"tier": Tier.T1})


def test_no_tier_change_no_notification(moderation_on, create_user):
    user = create_user()

    award_points(user, 10)
    penalize(user, ScoreEvent.Reason.REJECTED, 1)

    assert get_profile(user).tier == Tier.T0
    assert not Notification.objects.exists()


def test_site_admins_are_not_told_of_tier_changes(moderation_on, create_user):
    admin = create_user(is_superuser=True)

    award_points(admin, 1_000)

    assert not Notification.objects.exists()


def test_nothing_is_sent_while_moderation_is_off(settings, live_change, reviewer):
    settings.MODERATION_ENABLED = False

    add_comment(live_change, reviewer, "Hello")

    assert not Notification.objects.exists()


@pytest.mark.parametrize(
    ("target", "upheld", "expected"),
    [
        (Flag.Target.CHANGE, True, "The flag on your change to {object} was upheld."),
        (Flag.Target.CHANGE, False, "The flag on your change to {object} was dismissed."),
        (Flag.Target.DECISION, True, "The flag on your review of {object} was upheld."),
        (Flag.Target.DECISION, False, "The flag on your review of {object} was dismissed."),
    ],
)
def test_the_flagged_party_is_told_how_the_flag_ended(
    approved_change, reviewer, user_at, issue, target, upheld, expected
):
    contributor = approved_change.contributor
    flag = file_flag(approved_change, user_at(Tier.T1), target, "Wrong")
    resolver = user_at(Tier.T3)
    Notification.objects.all().delete()

    resolve(flag, resolver, upheld=upheld)

    flagged = contributor if target == Flag.Target.CHANGE else reviewer
    kind = Kind.FLAG_UPHELD if upheld else Kind.FLAG_DISMISSED
    [notification] = Notification.objects.filter(kind=kind)
    assert (notification.recipient, notification.actor) == (flagged, resolver)
    assert message(notification) == expected.format(object=issue)


def test_tier_notices_follow_the_tier_acted_at(moderation_on, create_user, settings):
    user = create_user()
    award_points(user, 1_000)
    Notification.objects.all().delete()
    # The thresholds drop: the stored tier (T1) lags behind the one they act at (T2).
    settings.MODERATION = {"TIERS": ((1, 500, 90), (2, 1_000, 95), (3, 50_000, 95))}

    award_points(user, 1)

    assert not Notification.objects.exists()

"""Flagging approved changes and review decisions, and resolving the flags (#712)."""

from http import HTTPStatus
from importlib import import_module
from unittest.mock import patch

import pytest
from django.apps import apps as django_apps
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import translation

from comicsdb.models import Issue
from moderation import conf, held, review
from moderation.flags import (
    UNIQUE_FLAG,
    FlagError,
    file_flag,
    refusal,
    resolvable_flags,
    resolve,
    revert_flagged,
)
from moderation.models import ChangeSet, Flag, ReviewComment, ScoreEvent, Tier
from moderation.permissions import can_resolve, can_revert_flagged, flaggable_targets
from moderation.review import approve, reject, revert_changeset
from moderation.services import EditMode, edit_mode, get_profile
from tests.moderation.conftest import issue_form_data, loaded_base
from tests.moderation.helpers import changeset_for, client_for, held_changeset

CHANGE = Flag.Target.CHANGE
DECISION = Flag.Target.DECISION


@pytest.fixture
def approved_change(issue, reviewer, website_request):
    """A T1 contributor's live description change to ``issue``, approved by ``reviewer``."""
    issue.desc = "Wrong description"
    issue.save()
    changeset = changeset_for(issue)
    approve(changeset, reviewer)
    changeset.refresh_from_db()
    return changeset


@pytest.fixture
def reporter(user_at):
    return user_at(Tier.T1)


@pytest.fixture
def resolver(user_at):
    return user_at(Tier.T3)


def _accuracy(user):
    return get_profile(user).accuracy


# Filing.


def test_t1_can_flag_an_approved_change_and_its_decision(approved_change, reporter):
    assert flaggable_targets(reporter, approved_change) == [CHANGE, DECISION]


def test_t0_cannot_flag(approved_change, user_at):
    assert flaggable_targets(user_at(Tier.T0), approved_change) == []
    with pytest.raises(FlagError):
        file_flag(approved_change, user_at(Tier.T0), CHANGE, "Wrong")


def test_nothing_to_flag_while_pending(issue, website_request, reporter):
    issue.title = "Pending"
    issue.save()

    assert flaggable_targets(reporter, changeset_for(issue)) == []


def test_contributor_cannot_flag_their_own_approved_change(approved_change):
    assert flaggable_targets(approved_change.contributor, approved_change) == []


def test_reviewer_cannot_flag_their_own_decision(approved_change, reviewer):
    assert flaggable_targets(reviewer, approved_change) == [CHANGE]


def test_contributor_can_flag_a_rejection(submit_issue_edit, issue, t0_user, user_at):
    submit_issue_edit(issue, desc="New")
    changeset = held_changeset()
    reject(changeset, user_at(Tier.T2), "No.")
    # Promoted to T1 since, so allowed to flag.
    profile = get_profile(t0_user)
    profile.points, profile.accuracy = 1_000, 100
    profile.save()

    assert flaggable_targets(t0_user, changeset) == [DECISION]


def test_flag_needs_a_reason(approved_change, reporter):
    with pytest.raises(FlagError, match="Say what"):
        file_flag(approved_change, reporter, CHANGE, "  ")


def test_one_open_flag_per_target(approved_change, reporter, user_at):
    file_flag(approved_change, reporter, CHANGE, "Wrong description")

    assert flaggable_targets(user_at(Tier.T1), approved_change) == [DECISION]
    with pytest.raises(FlagError):
        file_flag(approved_change, user_at(Tier.T1), CHANGE, "Also wrong")


def test_a_dismissed_flag_does_not_stop_another(approved_change, reporter, resolver, user_at):
    flag = file_flag(approved_change, reporter, CHANGE, "Wrong description")
    resolve(flag, resolver, upheld=False)

    assert CHANGE in flaggable_targets(user_at(Tier.T1), approved_change)


# Resolving.


def test_who_can_resolve(approved_change, reporter, resolver, reviewer, user_at, create_user):
    flag = file_flag(approved_change, reporter, CHANGE, "Wrong description")

    assert can_resolve(resolver, flag)
    assert can_resolve(create_user(is_superuser=True), flag)
    assert not can_resolve(user_at(Tier.T2), flag)
    # T3s who are party to it.
    for party in (reporter, reviewer, approved_change.contributor):
        profile = get_profile(party)
        profile.points, profile.accuracy = 50_000, 100
        profile.save()
        assert not can_resolve(party, flag)
    assert list(resolvable_flags(resolver)) == [flag]
    assert not resolvable_flags(reporter).exists()


def test_upheld_change_flag_costs_the_contributor(approved_change, reporter, resolver):
    contributor = approved_change.contributor
    before = _accuracy(contributor)
    flag = file_flag(approved_change, reporter, CHANGE, "Wrong description")

    resolve(flag, resolver, upheld=True, note="Checked the cover.")

    assert flag.upheld is True
    assert flag.resolved_by == resolver
    assert _accuracy(contributor) == before - conf.get("PENALTY_FLAGGED_CHANGE")
    event = ScoreEvent.objects.get(reason=ScoreEvent.Reason.FLAGGED_CHANGE)
    assert (event.user, event.changeset) == (contributor, approved_change)
    comment = ReviewComment.objects.get(changeset=approved_change)
    assert comment.author == resolver
    assert "Checked the cover." in comment.body
    # Not reverted unless asked.
    approved_change.refresh_from_db()
    assert approved_change.status == ChangeSet.Status.APPROVED


def test_upheld_decision_flag_costs_the_reviewer(approved_change, reporter, resolver, reviewer):
    contributor = approved_change.contributor
    contributor_before, reviewer_before = _accuracy(contributor), _accuracy(reviewer)
    flag = file_flag(approved_change, reporter, DECISION, "Should not have been approved")

    resolve(flag, resolver, upheld=True)

    assert _accuracy(reviewer) == reviewer_before - conf.get("PENALTY_FLAGGED_DECISION")
    assert _accuracy(contributor) == contributor_before
    assert ScoreEvent.objects.filter(
        user=reviewer, reason=ScoreEvent.Reason.FLAGGED_DECISION
    ).exists()


def test_dismissed_flag_costs_nothing(approved_change, reporter, resolver, reviewer):
    flag = file_flag(approved_change, reporter, DECISION, "Hmm")

    resolve(flag, resolver, upheld=False)

    assert flag.upheld is False
    assert not ScoreEvent.objects.filter(accuracy_delta__lt=0).exists()
    assert "dismissed" in ReviewComment.objects.get(changeset=approved_change).body


def test_upheld_flag_on_a_rejection_gives_back_its_penalty(
    submit_issue_edit, issue, t0_user, user_at, reporter, resolver
):
    submit_issue_edit(issue, desc="A good description")
    changeset = held_changeset()
    rejecter = user_at(Tier.T2)
    reject(changeset, rejecter, "No.")
    assert _accuracy(t0_user) == conf.get("ACCURACY_START") - conf.get("PENALTY_REJECTED")
    flag = file_flag(changeset, reporter, DECISION, "The description was right.")

    resolve(flag, resolver, upheld=True)

    assert _accuracy(t0_user) == conf.get("ACCURACY_START")
    assert ScoreEvent.objects.filter(
        user=t0_user, reason=ScoreEvent.Reason.PENALTY_REVERSED, accuracy_delta=1
    ).exists()
    assert _accuracy(rejecter) == conf.get("TIERS")[1][2] - conf.get("PENALTY_FLAGGED_DECISION")


def test_upheld_flag_on_a_rejection_that_cost_nothing(
    submit_issue_edit, issue, t0_user, user_at, reporter, resolver
):
    submit_issue_edit(issue, desc="A new description")
    edited = Issue.objects.get(pk=issue.pk)
    edited.title = "Edited meanwhile"
    edited.save()
    changeset = held_changeset()
    # Stale, so the rejection cost nothing.
    reject(changeset, user_at(Tier.T2), "It has been edited since.")
    flag = file_flag(changeset, reporter, DECISION, "Rejected for the wrong reason.")

    resolve(flag, resolver, upheld=True)

    assert _accuracy(t0_user) == conf.get("ACCURACY_START")
    assert not ScoreEvent.objects.filter(user=t0_user).exists()


def test_a_flag_is_resolved_once(approved_change, reporter, resolver, create_user):
    flag = file_flag(approved_change, reporter, CHANGE, "Wrong description")
    resolve(flag, resolver, upheld=True)

    with pytest.raises(FlagError):
        resolve(flag, create_user(is_superuser=True), upheld=True)

    assert ScoreEvent.objects.filter(reason=ScoreEvent.Reason.FLAGGED_CHANGE).count() == 1


# Reverting approved changes.


def test_upheld_flag_can_revert_an_approved_live_change(
    approved_change, issue, reporter, resolver, reviewer
):
    flag = file_flag(approved_change, reporter, CHANGE, "Wrong description")

    resolve(flag, resolver, upheld=True, revert=True)

    issue.refresh_from_db()
    assert issue.desc == ""
    approved_change.refresh_from_db()
    assert approved_change.status == ChangeSet.Status.REVERTED
    # Who approved it, and the points it earned, are kept.
    assert approved_change.reviewer == reviewer
    assert get_profile(approved_change.contributor).points >= approved_change.points_awarded
    assert (
        issue.history.first().history_change_reason == f"Reverted in review #{approved_change.pk}"
    )
    # The flag's penalty only: reverting costs nothing more.
    assert not ScoreEvent.objects.filter(reason=ScoreEvent.Reason.REVERTED).exists()
    assert "reverted" in ReviewComment.objects.get(changeset=approved_change).body


def test_upheld_flag_can_revert_an_approved_held_change(
    submit_issue_edit, issue, user_at, reporter, resolver
):
    old_desc = issue.desc
    submit_issue_edit(issue, desc="Wrong description")
    changeset = held_changeset()
    approve(changeset, user_at(Tier.T2))
    issue.refresh_from_db()
    assert issue.desc == "Wrong description"
    flag = file_flag(changeset, reporter, CHANGE, "Wrong description")

    resolve(flag, resolver, upheld=True, revert=True)

    issue.refresh_from_db()
    assert issue.desc == old_desc
    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.REVERTED


def test_a_refused_revert_resolves_nothing(approved_change, issue, reporter, resolver, create_user):
    # Another edit has since changed the same field.
    edited = Issue.objects.get(pk=issue.pk)
    edited.desc = "Fixed by someone else"
    edited._history_user = create_user()
    edited.save()
    flag = file_flag(approved_change, reporter, CHANGE, "Wrong description")
    before = _accuracy(approved_change.contributor)

    with pytest.raises(FlagError, match="changed since"):
        resolve(flag, resolver, upheld=True, revert=True)

    flag.refresh_from_db()
    assert flag.is_open
    assert _accuracy(approved_change.contributor) == before
    approved_change.refresh_from_db()
    assert approved_change.status == ChangeSet.Status.APPROVED


def test_dismissing_cannot_revert(approved_change, reporter, resolver):
    flag = file_flag(approved_change, reporter, CHANGE, "Wrong description")

    with pytest.raises(FlagError):
        resolve(flag, resolver, upheld=False, revert=True)


# Demotion.


def test_demoted_contributors_edits_are_held_again(approved_change, issue, reporter, resolver):
    contributor = approved_change.contributor
    # A T1 at the tier's minimum accuracy.
    assert get_profile(contributor).accuracy == 90
    assert edit_mode(contributor, Issue) == EditMode.LIVE_REVIEWED
    flag = file_flag(approved_change, reporter, CHANGE, "Wrong description")

    resolve(flag, resolver, upheld=True)

    profile = get_profile(contributor)
    assert profile.tier == Tier.T0
    assert edit_mode(contributor, Issue) == EditMode.HELD
    client = client_for(contributor)
    issue.refresh_from_db()
    response = client.post(
        reverse("issue:update", kwargs={"slug": issue.slug}),
        data={
            held.BASE_FIELD: loaded_base(client, issue),
            **issue_form_data(issue, desc="Held now"),
        },
    )
    assert response.status_code == HTTPStatus.FOUND, response.context["form"].errors
    issue.refresh_from_db()
    assert issue.desc != "Held now"
    held_change = ChangeSet.objects.get(mode=ChangeSet.Mode.HELD)
    assert held_change.contributor == contributor
    assert held_change.status == ChangeSet.Status.PENDING


def test_no_decision_flag_once_reverted_after_a_flag(
    approved_change, reporter, resolver, reviewer, user_at
):
    flag = file_flag(approved_change, reporter, CHANGE, "Wrong description")
    resolve(flag, resolver, upheld=True, revert=True)
    approved_change.refresh_from_db()
    assert approved_change.status == ChangeSet.Status.REVERTED
    # Who reverted it is recorded; the reviewer is still who approved it.
    assert approved_change.reverted_by == resolver
    assert approved_change.reverted_at is not None
    assert approved_change.reviewer == reviewer

    # Its status no longer says what the reviewer decided, so nobody flags the decision.
    assert flaggable_targets(approved_change.contributor, approved_change) == []
    assert flaggable_targets(user_at(Tier.T1), approved_change) == []


def test_contributor_can_appeal_a_reviewers_revert(issue, reviewer, website_request):
    issue.desc = "Reverted in review"
    issue.save()
    changeset = changeset_for(issue)
    # Enough accuracy to stay T1, and allowed to flag, after the revert's penalty.
    profile = get_profile(changeset.contributor)
    profile.accuracy = 100
    profile.save()
    revert_changeset(changeset, reviewer)

    assert flaggable_targets(changeset.contributor, changeset) == [DECISION]


def test_admins_cannot_resolve_flags_they_are_party_to(
    issue, website_request, reporter, create_user
):
    admin = create_user(is_superuser=True)
    issue.desc = "Approved by an admin"
    issue.save()
    changeset = changeset_for(issue)
    approve(changeset, admin)
    flag = file_flag(changeset, reporter, DECISION, "Should not have been approved")

    assert not can_resolve(admin, flag)
    assert not resolvable_flags(admin).exists()
    assert can_resolve(create_user(is_superuser=True), flag)
    with pytest.raises(FlagError):
        resolve(flag, admin, upheld=False)


def test_a_decision_flag_cannot_revert(approved_change, issue, reporter, resolver):
    flag = file_flag(approved_change, reporter, DECISION, "Should not have been approved")

    with pytest.raises(FlagError, match="flag on the change"):
        resolve(flag, resolver, upheld=True, revert=True)

    flag.refresh_from_db()
    assert flag.is_open
    issue.refresh_from_db()
    assert issue.desc == "Wrong description"


# Reverting after a flag was upheld without a revert.


def test_a_change_upheld_without_revert_can_be_reverted_later(
    approved_change, issue, reporter, resolver, user_at
):
    flag = file_flag(approved_change, reporter, CHANGE, "Wrong description")
    resolve(flag, resolver, upheld=True)
    other_resolver = user_at(Tier.T3)
    assert can_revert_flagged(other_resolver, approved_change)

    revert_flagged(approved_change, other_resolver)

    issue.refresh_from_db()
    assert issue.desc == ""
    assert approved_change.status == ChangeSet.Status.REVERTED
    assert approved_change.reverted_by == other_resolver
    # The flag carried the penalty: no more for the revert.
    assert ScoreEvent.objects.filter(accuracy_delta__lt=0).count() == 1
    assert not can_revert_flagged(other_resolver, approved_change)


def test_reverting_later_needs_an_upheld_change_flag(
    approved_change, reporter, resolver, reviewer, user_at
):
    assert not can_revert_flagged(resolver, approved_change)
    with pytest.raises(FlagError):
        revert_flagged(approved_change, resolver)
    # A dismissed one doesn't count, nor an upheld decision flag.
    resolve(file_flag(approved_change, reporter, CHANGE, "Wrong"), resolver, upheld=False)
    resolve(file_flag(approved_change, reporter, DECISION, "Wrong"), resolver, upheld=True)
    assert not can_revert_flagged(resolver, approved_change)


def test_reverting_later_is_for_resolvers_not_party_to_it(
    approved_change, reporter, resolver, reviewer, user_at
):
    resolve(file_flag(approved_change, reporter, CHANGE, "Wrong"), resolver, upheld=True)

    assert not can_revert_flagged(user_at(Tier.T2), approved_change)
    for party in (reviewer, approved_change.contributor):
        profile = get_profile(party)
        profile.points, profile.accuracy = 50_000, 100
        profile.save()
        assert not can_revert_flagged(party, approved_change)


# Edge cases.


def test_resolving_a_resolved_flag_says_so(approved_change, reporter, resolver, user_at):
    flag = file_flag(approved_change, reporter, CHANGE, "Wrong description")
    stale = Flag.objects.get(pk=flag.pk)
    resolve(flag, resolver, upheld=False)

    with pytest.raises(FlagError, match="already been resolved"):
        resolve(stale, user_at(Tier.T3), upheld=True, revert=True)


def test_nothing_to_flag_when_the_model_is_gone(approved_change, reporter):
    with patch.object(type(approved_change.content_type), "model_class", return_value=None):
        assert flaggable_targets(reporter, approved_change) == []


def test_clean_refuses_a_second_open_flag(approved_change, reporter, user_at):
    file_flag(approved_change, reporter, CHANGE, "Wrong description")
    second = Flag(
        changeset=approved_change, target=CHANGE, reporter=user_at(Tier.T1), reason="Again"
    )

    with pytest.raises(ValidationError, match="already flagged"):
        second.full_clean()


def test_other_integrity_errors_are_not_reported_as_duplicates(approved_change, reporter):
    with (
        patch.object(Flag.objects, "create", side_effect=IntegrityError("fk violation")),
        pytest.raises(IntegrityError),
    ):
        file_flag(approved_change, reporter, CHANGE, "Wrong description")


def test_a_reporter_cannot_revert_the_change_they_flagged(approved_change, resolver, user_at):
    reporter = user_at(Tier.T3)
    resolve(file_flag(approved_change, reporter, CHANGE, "Wrong"), resolver, upheld=True)

    assert not can_revert_flagged(reporter, approved_change)
    assert can_revert_flagged(user_at(Tier.T3), approved_change)


def test_resolution_comments_are_in_the_sites_language(
    approved_change, reporter, resolver, settings
):
    flag = file_flag(approved_change, reporter, CHANGE, "Wrong description")

    with translation.override("it"):
        resolve(flag, resolver, upheld=True, revert=True)

    body = ReviewComment.objects.get(changeset=approved_change).body
    assert body.startswith("Flag upheld: the change was wrong.")
    assert "The change has been reverted." in body


def test_migration_dismisses_duplicate_flags(approved_change, reporter, user_at):
    constraint = next(c for c in Flag._meta.constraints if c.name == UNIQUE_FLAG)
    with connection.schema_editor() as editor:
        editor.remove_constraint(Flag, constraint)
    other = user_at(Tier.T1)
    upheld = Flag.objects.create(
        changeset=approved_change, target=CHANGE, reporter=other, reason="b", upheld=True
    )
    open_flags = [
        Flag.objects.create(changeset=approved_change, target=CHANGE, reporter=r, reason="a")
        for r in (reporter, other)
    ]
    decision = Flag.objects.create(
        changeset=approved_change, target=DECISION, reporter=reporter, reason="c"
    )

    migration = import_module("moderation.migrations.0003_flags_and_penalty_reversal")
    migration.dismiss_duplicate_flags(django_apps, None)

    upheld.refresh_from_db()
    decision.refresh_from_db()
    assert upheld.upheld is True
    assert decision.is_open
    for flag in open_flags:
        flag.refresh_from_db()
        assert flag.upheld is False
        assert flag.resolved_at is not None
    # The constraint can be added again (once the deferred foreign key checks have run:
    # Postgres won't build an index while they are pending).
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    with connection.schema_editor() as editor:
        editor.add_constraint(Flag, constraint)


def test_losing_a_race_to_resolve_with_revert_says_already_resolved(
    approved_change, reporter, resolver, user_at
):
    flag = file_flag(approved_change, reporter, CHANGE, "Wrong description")
    real_revert = review.revert_approved

    def other_resolver_wins(changeset, user):
        # Another resolver upholds it, reverting the change, while this one waits.
        Flag.objects.filter(pk=flag.pk).update(upheld=True)
        ChangeSet.objects.filter(pk=changeset.pk).update(status=ChangeSet.Status.REVERTED)
        return real_revert(changeset, user)

    with (
        patch.object(review, "revert_approved", other_resolver_wins),
        pytest.raises(FlagError, match="already been resolved"),
    ):
        resolve(flag, user_at(Tier.T3), upheld=True, revert=True)


def test_flags_on_a_changeset_whose_model_is_gone_cannot_be_resolved(
    approved_change, reporter, resolver
):
    flag = file_flag(approved_change, reporter, CHANGE, "Wrong description")
    flag = Flag.objects.select_related("changeset__content_type").get(pk=flag.pk)

    with patch.object(type(flag.changeset.content_type), "model_class", return_value=None):
        assert not can_resolve(resolver, flag)


def test_decision_penalties_lock_both_profiles_in_one_order(
    approved_change, reporter, resolver, reviewer
):
    flag = file_flag(approved_change, reporter, DECISION, "Should not have been approved")

    with CaptureQueriesContext(connection) as queries:
        resolve(flag, resolver, upheld=True)

    profile_locks = [
        q["sql"]
        for q in queries.captured_queries
        if "moderation_contributorprofile" in q["sql"] and "FOR UPDATE" in q["sql"]
    ]
    # The first takes both, by pk, before either is changed.
    assert " IN (" in profile_locks[0]
    assert "ORDER BY" in profile_locks[0]


def test_refusal_says_already_flagged_only_to_those_who_could_flag_it(
    approved_change, reporter, user_at
):
    file_flag(approved_change, reporter, CHANGE, "Wrong description")
    file_flag(approved_change, reporter, DECISION, "Wrong decision")

    assert refusal(user_at(Tier.T1), approved_change) == "This has already been flagged."
    # The contributor could flag neither.
    assert refusal(approved_change.contributor, approved_change) == "You can't flag this."
    assert refusal(user_at(Tier.T0), approved_change) == "You can't flag this."

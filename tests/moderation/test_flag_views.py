"""The My contributions page, the tier badge, and the flag pages (#712)."""

from http import HTTPStatus

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from moderation.flags import file_flag
from moderation.models import ChangeSet, ContributorProfile, Flag, ReviewComment, ScoreEvent, Tier
from moderation.review import add_comment, approve
from moderation.services import get_profile
from tests.moderation.helpers import changeset_for, client_for


@pytest.fixture
def approved_change(issue, reviewer, website_request):
    issue.desc = "Wrong description"
    issue.save()
    changeset = changeset_for(issue)
    approve(changeset, reviewer)
    add_comment(changeset, reviewer, "Looks good.")
    changeset.refresh_from_db()
    return changeset


# My contributions.


def test_my_contributions_needs_moderation(settings, create_user):
    settings.MODERATION_ENABLED = False

    response = client_for(create_user()).get(reverse("moderation:mine"))

    assert response.status_code == HTTPStatus.NOT_FOUND


def test_my_contributions_needs_login(moderation_on, client):
    response = client.get(reverse("moderation:mine"))

    assert response.status_code == HTTPStatus.FOUND


def test_my_contributions_shows_standing_ledger_and_changes(approved_change):
    contributor = approved_change.contributor

    response = client_for(contributor).get(reverse("moderation:mine"))

    assert response.status_code == HTTPStatus.OK
    assert response.context["tier"] == Tier.T1
    assert response.context["profile"] == get_profile(contributor)
    progress = response.context["progress"]["next"]
    assert progress["tier"] == Tier.T2
    assert progress["points_needed"] == 10_000 - get_profile(contributor).points
    assert list(response.context["changesets"]) == [approved_change]
    assert [e.reason for e in response.context["ledger"]] == [ScoreEvent.Reason.APPROVED]
    content = response.content.decode()
    assert "Looks good." in content
    assert reverse("moderation:detail", args=[approved_change.pk]) in content


def test_my_contributions_shows_only_my_changes(approved_change, user_at):
    response = client_for(user_at(Tier.T1)).get(reverse("moderation:mine"))

    assert not response.context["changesets"]
    assert not response.context["ledger"]


# Tier badge.


def test_profile_shows_tier_badge(moderation_on, user_at, create_user):
    user = user_at(Tier.T2)

    response = client_for(create_user()).get(
        reverse("user-detail", kwargs={"username": user.username})
    )

    assert "Contributor tier T2" in response.content.decode()


def test_profile_has_no_tier_badge_while_moderation_is_off(settings, user_at, create_user):
    settings.MODERATION_ENABLED = False
    user = user_at(Tier.T2)

    response = client_for(create_user()).get(
        reverse("user-detail", kwargs={"username": user.username})
    )

    assert "Contributor tier" not in response.content.decode()


def test_own_profile_links_to_my_contributions(moderation_on, create_user):
    user = create_user()

    response = client_for(user).get(reverse("user-detail", kwargs={"username": user.username}))

    assert reverse("moderation:mine") in response.content.decode()


# Viewing and flagging.


def test_t1_can_view_a_reviewed_change_but_not_a_pending_one(approved_change, issue, user_at):
    t1 = client_for(user_at(Tier.T1))
    # The contributor's next edit opens a new, pending changeset.
    issue.desc = "Another edit"
    issue.save()
    pending = ChangeSet.objects.get(status=ChangeSet.Status.PENDING)

    reviewed = t1.get(reverse("moderation:detail", args=[approved_change.pk]))
    waiting = t1.get(reverse("moderation:detail", args=[pending.pk]))

    assert reviewed.status_code == HTTPStatus.OK
    assert waiting.status_code == HTTPStatus.FORBIDDEN


def test_t0_cannot_view_others_reviewed_changes(approved_change, user_at):
    response = client_for(user_at(Tier.T0)).get(
        reverse("moderation:detail", args=[approved_change.pk])
    )

    assert response.status_code == HTTPStatus.FORBIDDEN


def test_flag_through_the_page(approved_change, user_at):
    reporter = user_at(Tier.T1)
    client = client_for(reporter)
    page = client.get(reverse("moderation:detail", args=[approved_change.pk]))
    assert page.context["flag_form"] is not None

    response = client.post(
        reverse("moderation:flag", args=[approved_change.pk]),
        {"target": Flag.Target.CHANGE, "reason": "The description is wrong."},
    )

    assert response.status_code == HTTPStatus.FOUND
    flag = Flag.objects.get()
    assert (flag.reporter, flag.target, flag.reason) == (
        reporter,
        Flag.Target.CHANGE,
        "The description is wrong.",
    )


def test_flag_refused_for_a_target_not_offered(approved_change):
    client = client_for(approved_change.contributor)

    client.post(
        reverse("moderation:flag", args=[approved_change.pk]),
        {"target": Flag.Target.CHANGE, "reason": "My own change."},
    )

    assert not Flag.objects.exists()


def test_flag_queue_is_for_resolvers(approved_change, user_at):
    file_flag(approved_change, user_at(Tier.T1), Flag.Target.CHANGE, "Wrong")

    t2 = client_for(user_at(Tier.T2)).get(reverse("moderation:flags"))
    t3 = client_for(user_at(Tier.T3)).get(reverse("moderation:flags"))

    assert t2.status_code == HTTPStatus.FORBIDDEN
    assert t3.status_code == HTTPStatus.OK
    assert [flag.changeset for flag in t3.context["flags"]] == [approved_change]


def test_review_queue_links_resolvers_to_flags(approved_change, user_at):
    file_flag(approved_change, user_at(Tier.T1), Flag.Target.CHANGE, "Wrong")

    response = client_for(user_at(Tier.T3)).get(reverse("moderation:queue"))

    assert response.context["open_flags"] == 1
    assert reverse("moderation:flags") in response.content.decode()


def test_resolve_through_the_page(approved_change, issue, user_at):
    flag = file_flag(approved_change, user_at(Tier.T1), Flag.Target.CHANGE, "Wrong")
    client = client_for(user_at(Tier.T3))
    page = client.get(reverse("moderation:detail", args=[approved_change.pk]))
    assert page.context["flags"][0].resolvable
    assert page.context["flags"][0].revertible

    response = client.post(
        reverse("moderation:resolve_flag", args=[flag.pk]),
        {"decision": "uphold", "note": "Agreed.", "revert": "on"},
    )

    assert response.status_code == HTTPStatus.FOUND
    flag.refresh_from_db()
    assert flag.upheld is True
    approved_change.refresh_from_db()
    assert approved_change.status == ChangeSet.Status.REVERTED
    issue.refresh_from_db()
    assert issue.desc == ""
    assert ReviewComment.objects.filter(body__contains="Agreed.").exists()


def test_resolve_refused_for_non_resolvers(approved_change, user_at):
    flag = file_flag(approved_change, user_at(Tier.T1), Flag.Target.CHANGE, "Wrong")

    response = client_for(user_at(Tier.T2)).post(
        reverse("moderation:resolve_flag", args=[flag.pk]), {"decision": "uphold"}
    )

    assert response.status_code == HTTPStatus.FORBIDDEN
    flag.refresh_from_db()
    assert flag.is_open


def test_t1_can_view_but_not_comment_on_others_reviewed_changes(approved_change, user_at):
    client = client_for(user_at(Tier.T1))

    page = client.get(reverse("moderation:detail", args=[approved_change.pk]))
    response = client.post(
        reverse("moderation:comment", args=[approved_change.pk]), {"body": "Hello"}
    )

    assert page.status_code == HTTPStatus.OK
    assert not page.context["can_comment"]
    assert response.status_code == HTTPStatus.FORBIDDEN
    assert not ReviewComment.objects.filter(body="Hello").exists()


def test_a_reviewer_can_still_view_what_they_decided_after_a_demotion(approved_change, reviewer):
    profile = get_profile(reviewer)
    profile.points, profile.accuracy = 0, 50
    profile.save()

    response = client_for(reviewer).get(reverse("moderation:detail", args=[approved_change.pk]))

    assert response.status_code == HTTPStatus.OK


def test_no_revert_offered_on_a_decision_flag(approved_change, user_at):
    file_flag(approved_change, user_at(Tier.T1), Flag.Target.DECISION, "Wrong")

    page = client_for(user_at(Tier.T3)).get(reverse("moderation:detail", args=[approved_change.pk]))

    assert page.context["flags"][0].resolvable
    assert not page.context["flags"][0].revertible
    assert 'name="revert"' not in page.content.decode()


def test_pages_skip_changesets_whose_model_is_gone(moderation_on, make_stale_changeset, user_at):
    stale_changeset = make_stale_changeset()
    Flag.objects.create(
        changeset=stale_changeset,
        target=Flag.Target.CHANGE,
        reporter=user_at(Tier.T1),
        reason="Wrong",
    )

    mine = client_for(stale_changeset.contributor).get(reverse("moderation:mine"))
    flag_queue = client_for(user_at(Tier.T3)).get(reverse("moderation:flags"))
    queue = client_for(user_at(Tier.T3)).get(reverse("moderation:queue"))

    assert mine.status_code == HTTPStatus.OK
    assert not mine.context["changesets"]
    assert flag_queue.status_code == HTTPStatus.OK
    assert not flag_queue.context["flags"]
    assert queue.context["open_flags"] == 0


def test_admin_refuses_a_second_open_flag(approved_change, user_at, create_user):
    file_flag(approved_change, user_at(Tier.T1), Flag.Target.CHANGE, "Wrong")
    admin = create_user(is_superuser=True, is_staff=True)

    response = client_for(admin).post(
        reverse("admin:moderation_flag_add"),
        {"changeset": approved_change.pk, "target": Flag.Target.CHANGE, "reason": "Again"},
    )

    assert response.status_code == HTTPStatus.OK
    assert "already flagged" in response.content.decode()
    assert Flag.objects.count() == 1


def test_revert_later_through_the_page(approved_change, issue, user_at):
    flag = file_flag(approved_change, user_at(Tier.T1), Flag.Target.CHANGE, "Wrong")
    resolver = user_at(Tier.T3)
    client = client_for(resolver)
    client.post(reverse("moderation:resolve_flag", args=[flag.pk]), {"decision": "uphold"})
    page = client.get(reverse("moderation:detail", args=[approved_change.pk]))
    assert page.context["can_revert_flagged"]

    client.post(reverse("moderation:revert_flagged", args=[approved_change.pk]))

    approved_change.refresh_from_db()
    assert approved_change.status == ChangeSet.Status.REVERTED
    page = client.get(reverse("moderation:detail", args=[approved_change.pk]))
    content = page.content.decode()
    assert "Approved, then reverted by" in content
    assert resolver.username in content


def test_revert_later_refused_for_others(approved_change, user_at):
    flag = file_flag(approved_change, user_at(Tier.T1), Flag.Target.CHANGE, "Wrong")
    client_for(user_at(Tier.T3)).post(
        reverse("moderation:resolve_flag", args=[flag.pk]), {"decision": "uphold"}
    )

    client_for(user_at(Tier.T2)).post(
        reverse("moderation:revert_flagged", args=[approved_change.pk])
    )

    approved_change.refresh_from_db()
    assert approved_change.status == ChangeSet.Status.APPROVED


def test_flagging_something_already_flagged_says_so(approved_change, user_at):
    file_flag(approved_change, user_at(Tier.T1), Flag.Target.CHANGE, "Wrong")
    file_flag(approved_change, user_at(Tier.T1), Flag.Target.DECISION, "Wrong")

    response = client_for(user_at(Tier.T1)).post(
        reverse("moderation:flag", args=[approved_change.pk]),
        {"target": Flag.Target.CHANGE, "reason": "Also wrong"},
        follow=True,
    )

    assert [str(m) for m in response.context["messages"]] == ["This has already been flagged."]


def test_ledger_says_when_older_entries_are_hidden(moderation_on, create_user):
    user = create_user()
    events = [ScoreEvent(user=user, reason=ScoreEvent.Reason.ADJUSTMENT) for _ in range(50)]
    ScoreEvent.objects.bulk_create(events)
    client = client_for(user)

    full = client.get(reverse("moderation:mine"))
    ScoreEvent.objects.create(user=user, reason=ScoreEvent.Reason.ADJUSTMENT)
    over = client.get(reverse("moderation:mine"))

    assert len(full.context["ledger"]) == 50
    assert not full.context["ledger_truncated"]
    assert "The newest 50 entries." not in full.content.decode()
    assert len(over.context["ledger"]) == 50
    assert over.context["ledger_truncated"]
    assert "The newest 50 entries." in over.content.decode()


def test_my_contributions_does_not_create_a_profile(moderation_on, create_user):
    user = create_user()

    response = client_for(user).get(reverse("moderation:mine"))

    assert response.status_code == HTTPStatus.OK
    assert response.context["profile"].points == 0
    assert response.context["tier"] == Tier.T0
    assert not ContributorProfile.objects.filter(user=user).exists()


def _tier_lookups(queries):
    return sum('FROM "moderation_contributorprofile"' in query["sql"] for query in queries)


def test_a_refused_flag_looks_up_the_tier_once(approved_change, user_at):
    file_flag(approved_change, user_at(Tier.T1), Flag.Target.CHANGE, "Wrong")
    file_flag(approved_change, user_at(Tier.T1), Flag.Target.DECISION, "Wrong")
    client = client_for(user_at(Tier.T1))

    with CaptureQueriesContext(connection) as queries:
        client.post(
            reverse("moderation:flag", args=[approved_change.pk]),
            {"target": Flag.Target.CHANGE, "reason": "Also wrong"},
        )

    assert _tier_lookups(queries) == 1


def test_my_contributions_reads_the_profile_once(approved_change):
    """The page's tier comes from the profile it shows, and the navbar shares it."""
    client = client_for(approved_change.contributor)

    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse("moderation:mine"))

    assert response.context["tier"] == Tier.T1
    assert _tier_lookups(queries) == 1

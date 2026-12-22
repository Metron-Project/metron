"""Review notifications (#704): sending, wording, and where they show and are read."""

from http import HTTPStatus
from io import StringIO

import pytest
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from moderation.models import Tier
from moderation.notifications import Kind, changeset_of, message, notify, url
from moderation.services import get_profile
from notifications.models import Notification
from notifications.services import mark_read, unread
from tests.moderation.helpers import changeset_for, client_for
from users.models import NotificationDigest


@pytest.fixture
def changeset(issue, website_request):
    issue.desc = "New description"
    issue.save()
    return changeset_for(issue)


@pytest.fixture
def contributor(changeset):
    return changeset.contributor


# Sending.


def test_notify(changeset, contributor, reviewer):
    notification = notify(contributor, Kind.APPROVED, changeset=changeset, actor=reviewer)

    assert notification.recipient == contributor
    assert notification.kind == Kind.APPROVED
    assert changeset_of(notification) == changeset
    assert notification.actor == reviewer
    assert not notification.is_read


def test_nobody_is_told_about_their_own_doing(changeset, contributor):
    assert notify(contributor, Kind.COMMENTED, changeset=changeset, actor=contributor) is None
    assert not Notification.objects.exists()


@pytest.mark.parametrize("kind", [Kind.APPROVED, Kind.COMMENTED, Kind.DECISION_FLAGGED])
def test_changeset_kinds_need_a_changeset(moderation_on, create_user, kind):
    with pytest.raises(ValueError, match="changeset"):
        notify(create_user(), kind)


@pytest.mark.parametrize("kind", [Kind.PROMOTED, Kind.DEMOTED])
def test_tier_kinds_need_a_tier(moderation_on, create_user, kind):
    with pytest.raises(ValueError, match="tier"):
        notify(create_user(), kind)


def test_unknown_kinds_and_tiers_are_refused(moderation_on, changeset, contributor):
    with pytest.raises(ValueError, match="Unknown"):
        notify(contributor, "aproved", changeset=changeset)
    with pytest.raises(ValueError, match="tier"):
        notify(contributor, Kind.PROMOTED, tier=4)


def test_a_malformed_row_still_has_a_message(moderation_on, create_user, make_raw_notification):
    user = create_user()
    reverted = make_raw_notification(recipient=user, kind=Kind.REVERTED)
    promoted = make_raw_notification(recipient=user, kind=Kind.PROMOTED)
    bad_tier = make_raw_notification(recipient=user, kind=Kind.DEMOTED, data={"tier": 9})
    no_data = make_raw_notification(recipient=user, kind=Kind.DEMOTED, data=[9])
    unknown = make_raw_notification(recipient=user, kind="review.aproved")

    assert message(reverted) == "Your change to a change was reverted."
    assert message(promoted) == "You have been promoted to ?."
    assert message(bad_tier) == "You have been moved down to ?."
    assert message(no_data) == "You have been moved down to ?."
    assert message(unknown) == "Something happened to a change in review."
    response = client_for(user).get(reverse("notifications:list"))
    assert response.status_code == HTTPStatus.OK


def test_nothing_is_sent_while_moderation_is_off(settings, create_user):
    settings.MODERATION_ENABLED = False

    assert notify(create_user(), Kind.PROMOTED, tier=Tier.T1) is None
    assert not Notification.objects.exists()


# Wording and links.


def test_a_comment_message_to_someone_else_in_the_discussion(changeset, contributor, reviewer):
    notification = notify(reviewer, Kind.COMMENTED, changeset=changeset, actor=contributor)

    assert message(notification) == (
        f"{contributor.username} commented on the change to Final Crisis (2008) #1."
    )


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        (Kind.APPROVED, "Your change to Final Crisis (2008) #1 was approved."),
        (Kind.REJECTED, "Your change to Final Crisis (2008) #1 was rejected."),
        (Kind.REVERTED, "Your change to Final Crisis (2008) #1 was reverted."),
        (Kind.COMMENTED, "{actor} commented on your change to Final Crisis (2008) #1."),
        (Kind.CHANGE_FLAGGED, "Your change to Final Crisis (2008) #1 was flagged as wrong."),
        (Kind.DECISION_FLAGGED, "Your review of Final Crisis (2008) #1 was flagged as wrong."),
    ],
)
def test_changeset_messages(changeset, contributor, reviewer, kind, expected):
    notification = notify(contributor, kind, changeset=changeset, actor=reviewer)

    assert message(notification) == expected.format(actor=reviewer.username)
    assert url(notification) == reverse("moderation:detail", args=[changeset.pk])


@pytest.mark.parametrize(
    ("kind", "tier", "expected"),
    [
        (Kind.PROMOTED, Tier.T2, "You have been promoted to T2: reviewer."),
        (Kind.DEMOTED, Tier.T0, "You have been moved down to T0: edits held for review."),
    ],
)
def test_tier_messages(moderation_on, create_user, kind, tier, expected):
    notification = notify(create_user(), kind, tier=tier)

    assert message(notification) == expected
    assert url(notification) == reverse("moderation:mine")


def test_message_for_a_deleted_object(changeset, contributor, issue):
    notification = notify(contributor, Kind.REVERTED, changeset=changeset)
    issue.delete()
    notification.refresh_from_db()

    assert message(notification) == f"Your change to #{changeset.object_id} (deleted) was reverted."


# Reading.


def test_mark_read(moderation_on, create_user):
    user = create_user()
    first, second = (notify(user, Kind.PROMOTED, tier=Tier.T1) for _ in range(2))
    other = notify(create_user(), Kind.PROMOTED, tier=Tier.T1)

    assert mark_read(user, pk=first.pk) == 1
    assert list(unread(user)) == [second]
    assert mark_read(user) == 1
    assert not unread(user).exists()
    other.refresh_from_db()
    assert not other.is_read


# Pages.


def test_the_old_list_url_redirects(moderation_on, create_user):
    response = client_for(create_user()).get("/review/notifications/")

    assert response.status_code == HTTPStatus.MOVED_PERMANENTLY
    assert response.url == reverse("notifications:list")


def test_review_notifications_are_hidden_while_moderation_is_off(
    changeset, contributor, reviewer, settings
):
    # Their links lead to the review pages, which are off too (404).
    notification = notify(contributor, Kind.APPROVED, changeset=changeset, actor=reviewer)
    settings.MODERATION_ENABLED = False

    response = client_for(contributor).get(reverse("notifications:list"))

    assert response.status_code == HTTPStatus.OK
    assert list(response.context["notifications"]) == []
    assert response.context["notifications_link"].count == 0
    assert not unread(contributor).exists()
    # Hidden, not read or deleted: they come back when moderation is turned on again.
    settings.MODERATION_ENABLED = True
    assert list(unread(contributor)) == [notification]


def test_review_notifications_are_not_emailed_while_moderation_is_off(
    changeset, contributor, reviewer, settings, mailoutbox
):
    contributor.notification_digest = NotificationDigest.DAILY
    contributor.save()
    notify(contributor, Kind.APPROVED, changeset=changeset, actor=reviewer)
    settings.MODERATION_ENABLED = False

    call_command("send_notification_digests", stdout=StringIO())

    assert not mailoutbox
    assert Notification.objects.filter(emailed_at__isnull=True).count() == 1


def test_list_shows_only_my_notifications(changeset, contributor, reviewer, create_user):
    mine = notify(contributor, Kind.APPROVED, changeset=changeset, actor=reviewer)
    notify(create_user(), Kind.PROMOTED, tier=Tier.T1)

    response = client_for(contributor).get(reverse("notifications:list"))

    assert list(response.context["notifications"]) == [mine]
    assert response.context["notifications_link"].count == 1
    content = response.content.decode()
    assert "Your change to Final Crisis (2008) #1 was approved." in content


def test_list_skips_changesets_whose_model_is_gone(
    moderation_on, create_user, make_stale_changeset
):
    user = create_user()
    stale = make_stale_changeset(contributor=user)
    notify(user, Kind.APPROVED, changeset=stale)
    promoted = notify(user, Kind.PROMOTED, tier=Tier.T1)

    response = client_for(user).get(reverse("notifications:list"))

    assert response.status_code == HTTPStatus.OK
    assert list(response.context["notifications"]) == [promoted]
    # The counts match the list: the hidden one isn't counted.
    assert response.context["notifications_link"].count == 1
    assert response.context["notifications_link"].count == 1


def test_viewing_the_changeset_marks_its_notifications_read(
    changeset, contributor, reviewer, moderation_on
):
    approved = notify(contributor, Kind.APPROVED, changeset=changeset, actor=reviewer)
    promoted = notify(contributor, Kind.PROMOTED, tier=Tier.T2)

    response = client_for(contributor).get(reverse("moderation:detail", args=[changeset.pk]))

    approved.refresh_from_db()
    promoted.refresh_from_db()
    assert approved.is_read
    assert not promoted.is_read
    # Marked before the page renders, so the navbar counts it as read.
    assert response.context["notifications_link"].count == 1


def test_my_contributions_marks_tier_changes_read(changeset, contributor, reviewer):
    approved = notify(contributor, Kind.APPROVED, changeset=changeset, actor=reviewer)
    promoted = notify(contributor, Kind.PROMOTED, tier=Tier.T2)

    client_for(contributor).get(reverse("moderation:mine"))

    approved.refresh_from_db()
    promoted.refresh_from_db()
    assert promoted.is_read
    assert not approved.is_read


def test_others_viewing_the_changeset_mark_nothing_read(changeset, contributor, reviewer):
    notification = notify(contributor, Kind.APPROVED, changeset=changeset, actor=reviewer)

    client_for(reviewer).get(reverse("moderation:detail", args=[changeset.pk]))

    notification.refresh_from_db()
    assert not notification.is_read


def test_the_list_links_to_targets_and_marks_nothing_read(changeset, contributor, reviewer):
    notification = notify(contributor, Kind.APPROVED, changeset=changeset, actor=reviewer)

    response = client_for(contributor).get(reverse("notifications:list"))

    assert reverse("moderation:detail", args=[changeset.pk]) in response.content.decode()
    notification.refresh_from_db()
    assert not notification.is_read


def test_mark_all_read(moderation_on, create_user):
    user = create_user()
    notify(user, Kind.PROMOTED, tier=Tier.T1)
    notify(user, Kind.DEMOTED, tier=Tier.T0)

    response = client_for(user).post(reverse("notifications:mark_read"))

    assert response.status_code == HTTPStatus.FOUND
    assert not unread(user).exists()
    assert Notification.objects.filter(read_at__lte=timezone.now()).count() == 2


def test_a_refused_changeset_page_still_marks_its_notifications_read(
    changeset, contributor, reviewer, user_at
):
    # A reviewer told of a comment on a pending change, then demoted below the tier
    # that reviews it, can no longer open it.
    other_reviewer = user_at(Tier.T2)
    notification = notify(other_reviewer, Kind.COMMENTED, changeset=changeset, actor=contributor)
    profile = get_profile(other_reviewer)
    profile.points, profile.accuracy = 0, 100
    profile.save()

    response = client_for(other_reviewer).get(reverse("moderation:detail", args=[changeset.pk]))

    assert response.status_code == HTTPStatus.FORBIDDEN
    notification.refresh_from_db()
    assert notification.is_read


def test_a_refused_changeset_page_marks_only_the_users_own(
    changeset, contributor, reviewer, user_at
):
    notification = notify(contributor, Kind.APPROVED, changeset=changeset, actor=reviewer)

    response = client_for(user_at(Tier.T0)).get(reverse("moderation:detail", args=[changeset.pk]))

    assert response.status_code == HTTPStatus.FORBIDDEN
    notification.refresh_from_db()
    assert not notification.is_read


@pytest.mark.parametrize(
    "headers",
    [
        {"HTTP_SEC_PURPOSE": "prefetch"},
        {"HTTP_SEC_PURPOSE": "prefetch;prerender"},
        {"HTTP_PURPOSE": "prefetch"},
        {"HTTP_X_PURPOSE": "preview"},
        {"HTTP_X_MOZ": "prefetch"},
    ],
)
def test_a_prefetch_marks_nothing_read(changeset, contributor, reviewer, headers):
    approved = notify(contributor, Kind.APPROVED, changeset=changeset, actor=reviewer)
    promoted = notify(contributor, Kind.PROMOTED, tier=Tier.T2)
    client = client_for(contributor)

    client.get(reverse("moderation:detail", args=[changeset.pk]), **headers)
    client.get(reverse("moderation:mine"), **headers)

    approved.refresh_from_db()
    promoted.refresh_from_db()
    assert not approved.is_read
    assert not promoted.is_read


def test_commenting_marks_the_changesets_notifications_read(changeset, contributor, reviewer):
    notification = notify(contributor, Kind.COMMENTED, changeset=changeset, actor=reviewer)

    client_for(contributor).post(
        reverse("moderation:comment", args=[changeset.pk]), {"body": "Thanks!"}
    )

    notification.refresh_from_db()
    assert notification.is_read


def test_a_review_action_marks_the_changesets_notifications_read(changeset, contributor, reviewer):
    notification = notify(reviewer, Kind.COMMENTED, changeset=changeset, actor=contributor)

    client_for(reviewer).post(
        reverse("moderation:approve", args=[changeset.pk]),
        {"seen_refs": len(changeset.history_refs)},
    )

    notification.refresh_from_db()
    assert notification.is_read


def test_the_list_counts_unread_once(changeset, contributor, reviewer):
    notify(contributor, Kind.APPROVED, changeset=changeset, actor=reviewer)

    with CaptureQueriesContext(connection) as queries:
        client_for(contributor).get(reverse("notifications:list"))

    counts = [
        q["sql"]
        for q in queries.captured_queries
        if "COUNT(" in q["sql"]
        and "notifications_notification" in q["sql"]
        and "read_at" in q["sql"]
    ]
    assert len(counts) == 1


def test_deleting_a_changeset_deletes_its_notifications(changeset, contributor, reviewer):
    notify(contributor, Kind.APPROVED, changeset=changeset, actor=reviewer)
    promoted = notify(contributor, Kind.PROMOTED, tier=Tier.T2)

    changeset.delete()

    assert list(Notification.objects.all()) == [promoted]

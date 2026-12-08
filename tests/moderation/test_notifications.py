"""Review notifications (#704): sending, wording, the list page and the navbar link."""

from http import HTTPStatus

import pytest
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from django.utils import timezone

from moderation.models import ChangeSet, Notification, Tier
from moderation.notifications import mark_read, message, notify, unread, url
from tests.moderation.helpers import changeset_for, client_for

Kind = Notification.Kind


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
    assert notification.changeset == changeset
    assert notification.actor == reviewer
    assert not notification.is_read


def test_nobody_is_told_about_their_own_doing(changeset, contributor):
    assert notify(contributor, Kind.COMMENTED, changeset=changeset, actor=contributor) is None
    assert not Notification.objects.exists()


def test_nothing_is_sent_while_moderation_is_off(settings, create_user):
    settings.MODERATION_ENABLED = False

    assert notify(create_user(), Kind.PROMOTED, tier=Tier.T1) is None
    assert not Notification.objects.exists()


# Wording and links.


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
        (Kind.PROMOTED, Tier.T2, "You have been promoted to T2."),
        (Kind.DEMOTED, Tier.T0, "You have been moved down to T0."),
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

    assert mark_read(user, Notification.objects.filter(pk=first.pk)) == 1
    assert list(unread(user)) == [second]
    assert mark_read(user) == 1
    assert not unread(user).exists()
    other.refresh_from_db()
    assert not other.is_read


# Pages.


def test_list_needs_moderation(settings, create_user):
    settings.MODERATION_ENABLED = False

    response = client_for(create_user()).get(reverse("moderation:notifications"))

    assert response.status_code == HTTPStatus.NOT_FOUND


def test_list_needs_login(moderation_on, client):
    response = client.get(reverse("moderation:notifications"))

    assert response.status_code == HTTPStatus.FOUND


def test_list_shows_only_my_notifications(changeset, contributor, reviewer, create_user):
    mine = notify(contributor, Kind.APPROVED, changeset=changeset, actor=reviewer)
    notify(create_user(), Kind.PROMOTED, tier=Tier.T1)

    response = client_for(contributor).get(reverse("moderation:notifications"))

    assert list(response.context["notifications"]) == [mine]
    assert response.context["unread_count"] == 1
    content = response.content.decode()
    assert "Your change to Final Crisis (2008) #1 was approved." in content
    assert reverse("moderation:notification", args=[mine.pk]) in content


def test_list_skips_changesets_whose_model_is_gone(moderation_on, create_user):
    user = create_user()
    gone = ContentType.objects.create(app_label="comicsdb", model="gonemodel")
    stale = ChangeSet.objects.create(
        contributor=user, content_type=gone, object_id=1, mode=ChangeSet.Mode.LIVE
    )
    notify(user, Kind.APPROVED, changeset=stale)
    promoted = notify(user, Kind.PROMOTED, tier=Tier.T1)

    response = client_for(user).get(reverse("moderation:notifications"))

    assert response.status_code == HTTPStatus.OK
    assert list(response.context["notifications"]) == [promoted]


def test_opening_a_notification_marks_it_read(changeset, contributor, reviewer):
    notification = notify(contributor, Kind.APPROVED, changeset=changeset, actor=reviewer)

    response = client_for(contributor).get(
        reverse("moderation:notification", args=[notification.pk])
    )

    assert response.status_code == HTTPStatus.FOUND
    assert response.url == reverse("moderation:detail", args=[changeset.pk])
    notification.refresh_from_db()
    assert notification.is_read


def test_cannot_open_someone_elses_notification(changeset, contributor, reviewer, create_user):
    notification = notify(contributor, Kind.APPROVED, changeset=changeset, actor=reviewer)

    response = client_for(create_user()).get(
        reverse("moderation:notification", args=[notification.pk])
    )

    assert response.status_code == HTTPStatus.NOT_FOUND
    notification.refresh_from_db()
    assert not notification.is_read


def test_mark_all_read(moderation_on, create_user):
    user = create_user()
    notify(user, Kind.PROMOTED, tier=Tier.T1)
    notify(user, Kind.DEMOTED, tier=Tier.T0)

    response = client_for(user).post(reverse("moderation:notifications_read"))

    assert response.status_code == HTTPStatus.FOUND
    assert not unread(user).exists()
    assert Notification.objects.filter(read_at__lte=timezone.now()).count() == 2


# Navbar.


def test_navbar_shows_the_unread_count(moderation_on, create_user):
    user = create_user()
    notify(user, Kind.PROMOTED, tier=Tier.T1)

    response = client_for(user).get(reverse("moderation:mine"))

    assert response.context["review_notifications"].count == 1
    assert "Notifications: 1 unread" in response.content.decode()


def test_navbar_has_no_link_while_moderation_is_off(settings, create_user):
    settings.MODERATION_ENABLED = False

    response = client_for(create_user()).get("/")

    assert reverse("moderation:notifications") not in response.content.decode()


def test_navbar_has_no_link_for_anonymous_users(moderation_on, client):
    response = client.get("/")

    assert reverse("moderation:notifications") not in response.content.decode()

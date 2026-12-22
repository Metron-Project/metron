"""The notifications app: sending, the registry, listing, reading and the navbar link."""

from http import HTTPStatus

import pytest
from django.test import RequestFactory
from django.urls import reverse

from comicsdb.models import Publisher
from notifications import registry
from notifications.models import Notification
from notifications.services import (
    for_display,
    mark_read,
    mark_read_on,
    message,
    notify,
    unread,
    url,
    visible,
)
from tests.notifications.conftest import HIDDEN, PING, PingKind

pytestmark = pytest.mark.django_db


@pytest.fixture
def user(create_user):
    return create_user()


# Sending.


def test_notify(user, create_user):
    actor = create_user()

    notification = notify(user, PING, actor=actor, data={"n": 1})

    assert (notification.recipient, notification.kind, notification.actor) == (user, PING, actor)
    assert notification.data == {"n": 1}
    assert notification.target is None
    assert not notification.is_read


def test_notify_about_a_target(user, create_user):
    publisher = Publisher.objects.create(name="Marvel", edited_by=user, created_by=user)

    notification = notify(user, PING, target=publisher)

    notification.refresh_from_db()
    assert notification.target == publisher


def test_nobody_is_told_about_their_own_doing(user):
    assert notify(user, PING, actor=user) is None
    assert notify(None, PING) is None
    assert not Notification.objects.exists()


def test_unknown_kinds_are_refused(user):
    with pytest.raises(ValueError, match="Unknown"):
        notify(user, "test.nope")


# The registry.


def test_a_key_can_be_registered_once():
    with pytest.raises(ValueError, match="already registered"):
        registry.register(PingKind(PING, "Another ping"))


def test_registering_the_same_kind_again_is_harmless():
    kind = registry.get(PING)

    registry.register(kind)

    assert registry.get(PING) is kind


def test_an_unregistered_kind_still_has_a_message(user):
    notification = Notification.objects.create(recipient=user, kind="gone.away")

    assert message(notification) == "You have a notification."
    assert url(notification) == ""


# Showing.


def test_only_registered_kinds_are_visible(user):
    shown = notify(user, PING)
    Notification.objects.create(recipient=user, kind="gone.away")

    assert list(visible(user)) == [shown]


def test_a_kind_can_hide_its_notifications(user):
    shown = notify(user, PING)
    notify(user, HIDDEN)

    assert list(visible(user)) == [shown]
    assert list(unread(user)) == [shown]


def test_nothing_is_visible_without_kinds(user, monkeypatch):
    notify(user, PING)
    monkeypatch.setattr(registry, "_kinds", {})

    assert not visible(user).exists()


def test_for_display_loads_targets_together(user, django_assert_num_queries):
    for name in ("Marvel", "DC", "Image"):
        publisher = Publisher.objects.create(name=name, edited_by=user, created_by=user)
        notify(user, PING, target=publisher)

    # Content types are looked up once, then cached: not what is being counted.
    list(for_display(visible(user)))

    # The notifications with their actors, then each target model's objects.
    with django_assert_num_queries(2):
        names = {str(n.target) for n in for_display(visible(user))}

    assert names == {"Marvel", "DC", "Image"}


# Reading.


def test_mark_read(user, create_user):
    first, second = notify(user, PING), notify(user, PING)
    other = notify(create_user(), PING)

    assert mark_read(user, pk=first.pk) == 1
    assert list(unread(user)) == [second]
    assert mark_read(user) == 1
    other.refresh_from_db()
    assert not other.is_read


def test_mark_read_by_target_and_kind(user):
    publisher = Publisher.objects.create(name="Marvel", edited_by=user, created_by=user)
    about = notify(user, PING, target=publisher)
    other_kind = notify(user, HIDDEN, target=publisher)
    unrelated = notify(user, PING)

    assert mark_read(user, target=publisher, kinds=[PING]) == 1

    assert list(Notification.objects.filter(read_at__isnull=False)) == [about]
    assert {other_kind, unrelated} == set(Notification.objects.filter(read_at__isnull=True))


@pytest.mark.parametrize(
    ("headers", "marked"),
    [({}, 1), ({"HTTP_SEC_PURPOSE": "prefetch"}, 0), ({"HTTP_X_MOZ": "prefetch"}, 0)],
)
def test_mark_read_on_skips_prefetches(user, headers, marked):
    notify(user, PING)
    request = RequestFactory().get("/", **headers)
    request.user = user

    assert mark_read_on(request) == marked


# Pages.


def test_list_needs_login(client):
    response = client.get(reverse("notifications:list"))

    assert response.status_code == HTTPStatus.FOUND


def test_list_shows_only_my_visible_notifications(user, create_user, client_for):
    actor = create_user()
    mine = notify(user, PING, actor=actor)
    notify(user, HIDDEN)
    notify(create_user(), PING)

    response = client_for(user).get(reverse("notifications:list"))

    assert list(response.context["notifications"]) == [mine]
    assert response.context["notifications_link"].count == 1
    content = response.content.decode()
    assert f"Ping from {actor}." in content
    assert 'href="/ping/"' in content
    # Listing marks nothing read.
    mine.refresh_from_db()
    assert not mine.is_read


def test_an_empty_list(user, client_for):
    response = client_for(user).get(reverse("notifications:list"))

    assert "No notifications yet." in response.content.decode()


def test_mark_all_read(user, client_for):
    notify(user, PING)
    notify(user, PING)

    response = client_for(user).post(reverse("notifications:mark_read"))

    assert response.status_code == HTTPStatus.FOUND
    assert response.url == reverse("notifications:list")
    assert not unread(user).exists()


def test_mark_all_read_needs_a_post(user, client_for):
    response = client_for(user).get(reverse("notifications:mark_read"))

    assert response.status_code == HTTPStatus.METHOD_NOT_ALLOWED


# Navbar.


def test_navbar_shows_the_unread_count_while_moderation_is_off(user, client_for, settings):
    settings.MODERATION_ENABLED = False
    notify(user, PING)

    response = client_for(user).get("/")

    content = response.content.decode()
    assert reverse("notifications:list") in content
    assert "Notifications: 1 unread" in content


def test_navbar_has_no_link_for_anonymous_users(client):
    response = client.get("/")

    assert reverse("notifications:list") not in response.content.decode()

"""Email digests of notifications, and the account setting for them (#713)."""

from datetime import timedelta
from io import StringIO
from unittest.mock import patch

import pytest
from django.core.mail import EmailMultiAlternatives
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from notifications import digests
from notifications.digests import due_users
from notifications.models import Notification
from notifications.services import notify
from tests.notifications.conftest import PING
from users.forms import CustomUserChangeForm
from users.models import NotificationDigest


@pytest.fixture
def subscriber(create_user):
    """Make a user who gets digests, with one unread notification."""

    def make(digest=NotificationDigest.DAILY, **fields):
        user = create_user(notification_digest=digest, **fields)
        notify(user, PING)
        return user

    return make


def run(*args):
    out = StringIO()
    call_command("send_notification_digests", *args, stdout=out)
    return out.getvalue()


# Who is due.


@pytest.mark.parametrize(
    ("digest", "last_sent", "due"),
    [
        (NotificationDigest.OFF, None, False),
        (NotificationDigest.DAILY, None, True),
        # Up to 12 hours early still counts: e.g. the day after a late catch-up run.
        (NotificationDigest.DAILY, timedelta(hours=19), True),
        (NotificationDigest.DAILY, timedelta(hours=12), True),
        (NotificationDigest.DAILY, timedelta(hours=11), False),
        (NotificationDigest.WEEKLY, timedelta(days=6, hours=12), True),
        (NotificationDigest.WEEKLY, timedelta(days=6), False),
    ],
)
def test_who_is_due(create_user, digest, last_sent, due):
    now = timezone.now()
    user = create_user(
        notification_digest=digest,
        notification_digest_sent_at=None if last_sent is None else now - last_sent,
    )

    assert (user in due_users(now)) is due


def test_inactive_users_and_those_without_email_are_not_due(create_user):
    now = timezone.now()
    inactive = create_user(notification_digest=NotificationDigest.DAILY, is_active=False)
    no_email = create_user(notification_digest=NotificationDigest.DAILY)
    no_email.email = ""
    no_email.save()

    assert not {inactive, no_email} & set(due_users(now))


# Sending.


def test_a_digest_lists_the_unread_notifications(subscriber, create_user, mailoutbox, settings):
    settings.SITE_URL = "https://metron.example"
    user = subscriber()
    actor = create_user()
    notify(user, PING, actor=actor)

    output = run()

    [email] = mailoutbox
    assert email.to == [user.email]
    assert email.subject == "Your Metron notifications"
    assert "Ping from nobody." in email.body
    assert f"Ping from {actor}." in email.body
    # Links start with settings.SITE_URL.
    assert "https://metron.example/ping/" in email.body
    assert "https://metron.example" + reverse("notifications:list") in email.body
    assert "https://metron.example" + reverse("change_profile") in email.body
    [(html, mimetype)] = email.alternatives
    assert mimetype == "text/html"
    assert f"Ping from {actor}." in html
    assert "Sent 1 notification digest(s); 0 failed." in output
    assert not Notification.objects.filter(recipient=user, emailed_at__isnull=True).exists()
    user.refresh_from_db()
    assert user.notification_digest_sent_at is not None


def test_each_notification_is_emailed_once(subscriber, mailoutbox):
    user = subscriber()
    run()
    # Due again, but nothing new since.
    user.notification_digest_sent_at = timezone.now() - timedelta(days=2)
    user.save()

    run()

    assert len(mailoutbox) == 1


def test_read_notifications_are_not_emailed(subscriber, mailoutbox):
    user = subscriber()
    Notification.objects.filter(recipient=user).update(read_at=timezone.now())

    run()

    assert not mailoutbox
    user.refresh_from_db()
    # Nothing was sent, so the period doesn't restart.
    assert user.notification_digest_sent_at is None


def test_users_who_turned_digests_off_get_nothing(subscriber, mailoutbox):
    subscriber(digest=NotificationDigest.OFF)

    run()

    assert not mailoutbox


def test_base_url(subscriber, mailoutbox):
    subscriber()

    run("--base-url", "https://example.org/")

    assert "https://example.org/ping/" in mailoutbox[0].body


def test_dry_run_sends_and_marks_nothing(subscriber, mailoutbox):
    user = subscriber()

    output = run("--dry-run")

    assert f"Would email {user.username}: 1 notification(s)" in output
    assert not mailoutbox
    assert Notification.objects.filter(emailed_at__isnull=True).count() == 1


def test_digests_are_sent_while_moderation_is_off(subscriber, mailoutbox, settings):
    subscriber()
    settings.MODERATION_ENABLED = False

    run()

    assert len(mailoutbox) == 1


def test_hidden_notifications_are_not_emailed(create_user, mailoutbox):
    user = create_user(notification_digest=NotificationDigest.DAILY)
    notify(user, "test.hidden")

    run()

    assert not mailoutbox


def test_the_old_command_name_still_works(subscriber, mailoutbox):
    subscriber()
    out, err = StringIO(), StringIO()

    call_command("send_review_digests", stdout=out, stderr=err)

    assert len(mailoutbox) == 1
    assert "deprecated" in err.getvalue()


def test_a_failed_send_keeps_the_notifications_for_next_time(subscriber, mailoutbox):
    failing, working = subscriber(), subscriber()
    # create_user gives every test user the same address: give the failing one its own.
    failing.email = "failing@example.com"
    failing.save()
    real_send = EmailMultiAlternatives.send

    def send(email, *args, **kwargs):
        if email.to == ["failing@example.com"]:
            raise ConnectionError("mail server down")
        return real_send(email, *args, **kwargs)

    with patch.object(EmailMultiAlternatives, "send", send):
        output = run()

    assert "Sent 1 notification digest(s); 1 failed." in output
    assert [email.to for email in mailoutbox] == [[working.email]]
    assert Notification.objects.filter(recipient=failing, emailed_at__isnull=True).exists()
    failing.refresh_from_db()
    assert failing.notification_digest_sent_at is None


# The account setting.


def test_the_setting_is_offered_while_moderation_is_off(settings, create_user):
    settings.MODERATION_ENABLED = False

    assert "notification_digest" in CustomUserChangeForm(instance=create_user()).fields


def _profile_data(user, **fields):
    return {
        "username": user.username,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "email": user.email,
        "bio": user.bio,
        **fields,
    }


def test_the_setting_can_be_changed(create_user, client_for):
    user = create_user()

    client_for(user).post(
        reverse("change_profile"), _profile_data(user, notification_digest="weekly")
    )

    user.refresh_from_db()
    assert user.notification_digest == NotificationDigest.WEEKLY


def test_leaving_the_setting_out_keeps_it(create_user, client_for):
    user = create_user(notification_digest=NotificationDigest.DAILY)

    client_for(user).post(reverse("change_profile"), _profile_data(user, bio="New bio"))

    user.refresh_from_db()
    assert user.bio == "New bio"
    assert user.notification_digest == NotificationDigest.DAILY


def test_overlapping_runs_send_one_digest(subscriber, mailoutbox):
    user = subscriber()
    now = timezone.now()
    # Another run has claimed this user's digest, and is sending it.
    assert digests._claim(user, now) is not None

    run()

    assert not mailoutbox
    assert digests.send_digest(user, now, "https://metron.example") == 0


def test_the_digest_is_claimed_before_it_is_sent(subscriber):
    user = subscriber()
    marked_when_sent = []

    def send(email, *args, **kwargs):
        marked_when_sent.append(
            not Notification.objects.filter(recipient=user, emailed_at__isnull=True).exists()
        )
        return 1

    with patch.object(EmailMultiAlternatives, "send", send):
        run()

    assert marked_when_sent == [True]


def test_notifications_deleted_after_the_claim_send_nothing(subscriber, mailoutbox, monkeypatch):
    user = subscriber()
    claim = digests._claim

    def claim_then_delete(*args):
        claimed = claim(*args)
        Notification.objects.filter(recipient=user).delete()
        return claimed

    monkeypatch.setattr(digests, "_claim", claim_then_delete)

    output = run()

    assert not mailoutbox
    assert "Sent 0 notification digest(s)" in output
    user.refresh_from_db()
    # Released: the next digest isn't held back a period.
    assert user.notification_digest_sent_at is None


def test_a_user_row_held_elsewhere_is_waited_for_not_skipped(subscriber):
    user = subscriber()

    with CaptureQueriesContext(connection) as queries:
        run()

    [user_lock] = [
        q["sql"]
        for q in queries.captured_queries
        if "FOR UPDATE" in q["sql"] and '"users_customuser"' in q["sql"].split("FROM")[1][:40]
    ]
    assert "SKIP LOCKED" not in user_lock
    user.refresh_from_db()
    assert user.notification_digest_sent_at is not None

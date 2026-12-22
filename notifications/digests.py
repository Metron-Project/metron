"""Email digests of notifications (#713).

Users who opt in (``CustomUser.notification_digest``) get at most one email per period,
listing their notifications that are still unread and haven't been emailed.
``send_notification_digests`` sends them; schedule it daily (see ``DEPLOYMENT.md``).
"""

from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.db.models import Q
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext as _

from notifications import services
from notifications.models import Notification
from users.models import CustomUser, NotificationDigest

#: How long each digest setting waits between emails.
PERIODS = {
    NotificationDigest.DAILY: timedelta(days=1),
    NotificationDigest.WEEKLY: timedelta(days=7),
}
#: Slack, so a run that comes early still counts: e.g. the day after a late catch-up run
#: (a timer's ``Persistent=true`` after downtime), the on-time run still sends. Short of
#: the shortest period, so two runs on one day can't both send.
SLACK = timedelta(hours=12)


def _due(now):
    due = Q()
    for frequency, period in PERIODS.items():
        cutoff = now - period + SLACK
        due |= Q(notification_digest=frequency) & (
            Q(notification_digest_sent_at__isnull=True) | Q(notification_digest_sent_at__lte=cutoff)
        )
    return due


def due_users(now):
    """The active users with an email address whose digest is due at ``now``."""
    return CustomUser.objects.filter(_due(now), is_active=True).exclude(email="").order_by("pk")


def pending(user):
    """``user``'s notifications for a digest: unread, not yet emailed, and showable."""
    return services.unread(user).filter(emailed_at__isnull=True).order_by("created_on", "pk")


def _claim(user, now):
    """Claim ``user``'s digest for this run: mark their pending notifications emailed and
    the digest sent, in a short transaction of its own.

    The user's row is locked (waiting for a moment if something else, e.g. a login,
    holds it), and they must still be due once it is, so two overlapping runs can't both
    send it. Notifications another run has locked are skipped. Nothing is held locked
    while the email goes out.

    Returns:
        The claimed notifications' pks and the user's previous
        ``notification_digest_sent_at``,
        or ``None`` if there is nothing to send.
    """
    with transaction.atomic():
        # Evaluated, so the lock is taken: exists() would drop FOR UPDATE. Not skip_locked:
        # a row held by an unrelated save (a login's last_login) would lose the user
        # their digest for the day.
        locked = list(
            CustomUser.objects.select_for_update()
            .filter(_due(now), pk=user.pk)
            .values_list("notification_digest_sent_at", flat=True)
        )
        if not locked:
            return None
        previous = locked[0]
        pks = list(
            pending(user)
            .select_for_update(skip_locked=True, of=("self",))
            .values_list("pk", flat=True)
        )
        if not pks:
            return None
        Notification.objects.filter(pk__in=pks).update(emailed_at=now)
        CustomUser.objects.filter(pk=user.pk).update(notification_digest_sent_at=now)
    return pks, previous


def _release(user, pks, now, previous):
    """Undo ``_claim`` after a failed send, so the next run sends them."""
    with transaction.atomic():
        Notification.objects.filter(pk__in=pks, emailed_at=now).update(emailed_at=None)
        CustomUser.objects.filter(pk=user.pk, notification_digest_sent_at=now).update(
            notification_digest_sent_at=previous
        )


def _email(user, items, base_url):
    """The digest email of ``items``, worded in the site's language as its other emails are."""
    with translation.override(settings.LANGUAGE_CODE):
        context = {
            "user": user,
            "items": [
                {
                    "message": services.message(item),
                    "url": base_url + services.url(item),
                }
                for item in items
            ],
            "notifications_url": base_url + reverse("notifications:list"),
            "settings_url": base_url + reverse("change_profile"),
        }
        subject = _("Your Metron notifications")
        text = render_to_string("notifications/emails/digest.txt", context)
        html = render_to_string("notifications/emails/digest.html", context)
    email = EmailMultiAlternatives(subject=subject, body=text, to=[user.email])
    email.attach_alternative(html, "text/html")
    return email


def send_digest(user, now, base_url):
    """Email ``user`` their digest, if they still have one due.

    Claimed first (``_claim``), then sent with no transaction open; a failed send
    releases the claim and raises.

    Returns:
        How many notifications were emailed: 0 if there was nothing to send, or another
        run is sending it.
    """
    claimed = _claim(user, now)
    if claimed is None:
        return 0
    pks, previous = claimed
    items = list(
        services.for_display(Notification.objects.filter(pk__in=pks)).order_by("created_on", "pk")
    )
    if not items:
        # Deleted since they were claimed (e.g. with what they were about): nothing to send.
        _release(user, pks, now, previous)
        return 0
    try:
        _email(user, items, base_url).send()
    except BaseException:
        _release(user, pks, now, previous)
        raise
    return len(items)

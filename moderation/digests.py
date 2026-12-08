"""Email digests of review notifications (#713).

Users who opt in (``CustomUser.review_digest``) get at most one email per period, listing
their review notifications that are still unread and haven't been emailed.
``send_review_digests`` sends them; schedule it daily (see ``DEPLOYMENT.md``).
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

from moderation import notifications
from moderation.models import Notification
from users.models import CustomUser, ReviewDigest

#: How long each digest setting waits between emails.
PERIODS = {ReviewDigest.DAILY: timedelta(days=1), ReviewDigest.WEEKLY: timedelta(days=7)}
#: Slack, so a daily job that starts a little earlier than the day before still sends.
SLACK = timedelta(hours=1)


def due_users(now):
    """The active users with an email address whose digest is due at ``now``."""
    due = Q()
    for frequency, period in PERIODS.items():
        cutoff = now - period + SLACK
        due |= Q(review_digest=frequency) & (
            Q(review_digest_sent_at__isnull=True) | Q(review_digest_sent_at__lte=cutoff)
        )
    return CustomUser.objects.filter(due, is_active=True).exclude(email="").order_by("pk")


def pending(user):
    """``user``'s notifications for a digest: unread, not yet emailed, and showable."""
    return (
        notifications.unread(user)
        .filter(emailed_at__isnull=True)
        .select_related("actor", "changeset__content_type")
        .order_by("created_on", "pk")
    )


def send_digest(user, items, now, base_url):
    """Email ``user`` the notifications ``items`` and mark them emailed.

    Worded in the site's language, as the site's other emails are. The notifications
    are marked before sending, in one transaction with it, so a failed send leaves them
    for the next digest.
    """
    with translation.override(settings.LANGUAGE_CODE):
        context = {
            "user": user,
            "items": [
                {
                    "message": notifications.message(item),
                    "url": base_url + notifications.url(item),
                }
                for item in items
            ],
            "notifications_url": base_url + reverse("moderation:notifications"),
            "settings_url": base_url + reverse("change_profile"),
        }
        subject = _("Your Metron review notifications")
        text = render_to_string("moderation/emails/review_digest.txt", context)
        html = render_to_string("moderation/emails/review_digest.html", context)
    email = EmailMultiAlternatives(subject=subject, body=text, to=[user.email])
    email.attach_alternative(html, "text/html")
    with transaction.atomic():
        Notification.objects.filter(pk__in=[item.pk for item in items]).update(emailed_at=now)
        CustomUser.objects.filter(pk=user.pk).update(review_digest_sent_at=now)
        email.send()

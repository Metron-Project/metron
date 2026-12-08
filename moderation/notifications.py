"""In-app notifications for the review system (#704).

One recipient each, stored as what happened (``Notification.Kind``) and worded when
shown, so each reader sees them in their own language. The wiki keeps using
``django_nyt``, whose subscriptions and stored message text don't fit notices addressed
to a single contributor.
"""

from django.urls import reverse
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.translation import gettext as _

from moderation import conf
from moderation.models import Notification, Tier

Kind = Notification.Kind


def notify(recipient, kind, *, changeset=None, actor=None, tier=None):
    """Tell ``recipient`` that ``kind`` happened, e.g. their change was approved.

    Nobody is told about their own doing (``actor`` is ``recipient``), and nothing is
    sent while the review system is off. Written in the caller's transaction, so it is
    rolled back with the action it reports.

    Returns:
        The ``Notification``, or ``None`` if none was sent.
    """
    if not conf.enabled() or recipient is None:
        return None
    if actor is not None and actor.pk == recipient.pk:
        return None
    return Notification.objects.create(
        recipient=recipient, kind=kind, changeset=changeset, actor=actor, tier=tier
    )


def _object_name(changeset):
    target = changeset.target
    if target is not None:
        return str(target)
    if changeset.object_id is not None:
        return _("#%(id)s (deleted)") % {"id": changeset.object_id}
    return _("a new %(model)s") % {"model": changeset.content_type.name}


def message(notification):
    """``notification``'s text, in the active language."""
    kind = notification.kind
    values = {
        "actor": notification.actor.username if notification.actor else _("Someone"),
        "tier": Tier(notification.tier).name if notification.tier is not None else "",
    }
    if notification.changeset is not None:
        values["object"] = _object_name(notification.changeset)
    texts = {
        Kind.APPROVED: _("Your change to %(object)s was approved."),
        Kind.REJECTED: _("Your change to %(object)s was rejected."),
        Kind.REVERTED: _("Your change to %(object)s was reverted."),
        Kind.COMMENTED: _("%(actor)s commented on your change to %(object)s."),
        Kind.PROMOTED: _("You have been promoted to %(tier)s."),
        Kind.DEMOTED: _("You have been moved down to %(tier)s."),
        Kind.CHANGE_FLAGGED: _("Your change to %(object)s was flagged as wrong."),
        Kind.DECISION_FLAGGED: _("Your review of %(object)s was flagged as wrong."),
    }
    return texts[kind] % values


def url(notification):
    """Where ``notification`` leads: its changeset, or My contributions."""
    if notification.changeset_id is not None:
        return reverse("moderation:detail", args=[notification.changeset_id])
    return reverse("moderation:mine")


def unread(user):
    """``user``'s unread notifications."""
    return Notification.objects.filter(recipient=user, read_at__isnull=True)


def mark_read(user, notifications=None):
    """Mark ``user``'s ``notifications`` (a queryset; all of them by default) read.

    Returns:
        How many were marked.
    """
    queryset = unread(user)
    if notifications is not None:
        queryset = queryset.filter(pk__in=notifications.values("pk"))
    return queryset.update(read_at=timezone.now())


class NotificationsLink:
    """The navbar's notifications link. Lazy: the query runs only if a template asks."""

    def __init__(self, user):
        self.user = user

    @cached_property
    def shown(self):
        """Shown to logged-in users while the review system is on."""
        return conf.enabled() and self.user.is_authenticated

    @cached_property
    def count(self):
        """How many unread notifications the user has."""
        return unread(self.user).count() if self.shown else 0

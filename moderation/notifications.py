"""In-app notifications for the review system (#704).

One recipient each, stored as what happened (``Notification.Kind``) and worded when
shown, so each reader sees them in their own language. The wiki keeps using
``django_nyt``, whose subscriptions and stored message text don't fit notices addressed
to a single contributor.
"""

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.translation import gettext as _

from moderation import conf
from moderation.models import Notification, Tier
from moderation.services import root_content_types

Kind = Notification.Kind

#: Kinds about a tier change; every other kind is about a changeset.
TIER_KINDS = frozenset({Kind.PROMOTED, Kind.DEMOTED})


def notify(recipient, kind, *, changeset=None, actor=None, tier=None):
    """Tell ``recipient`` that ``kind`` happened, e.g. their change was approved.

    Nobody is told about their own doing (``actor`` is ``recipient``), and nothing is
    sent while the review system is off. Written in the caller's transaction, so it is
    rolled back with the action it reports.

    Returns:
        The ``Notification``, or ``None`` if none was sent.

    Raises:
        ValueError: An unknown ``kind``, a tier kind without a valid ``tier``, or
            another kind without ``changeset``.
    """
    if kind not in Kind.values:
        raise ValueError(f"Unknown notification kind: {kind!r}.")
    if kind in TIER_KINDS and tier not in Tier.values:
        raise ValueError(f"A {kind} notification needs the new tier, not {tier!r}.")
    if kind not in TIER_KINDS and changeset is None:
        raise ValueError(f"A {kind} notification needs its changeset.")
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
    # Fallbacks for rows notify() wouldn't write, so one can't break the page.
    values = {
        "actor": notification.actor.username if notification.actor else _("Someone"),
        # The tier's label ("T2: reviewer"), which says what it allows.
        "tier": Tier(notification.tier).label if notification.tier in Tier.values else "?",
        "object": _("a change"),
    }
    if notification.changeset is not None:
        values["object"] = _object_name(notification.changeset)
    # A flag's outcome, or a comment, can go to someone other than the contributor: the
    # reviewer (a flag on their decision) or anyone else in the discussion (a comment).
    on_review = (
        notification.changeset is not None
        and notification.recipient_id != notification.changeset.contributor_id
    )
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
    if on_review:
        texts[Kind.COMMENTED] = _("%(actor)s commented on the change to %(object)s.")
        texts[Kind.FLAG_UPHELD] = _("The flag on your review of %(object)s was upheld.")
        texts[Kind.FLAG_DISMISSED] = _("The flag on your review of %(object)s was dismissed.")
    else:
        texts[Kind.FLAG_UPHELD] = _("The flag on your change to %(object)s was upheld.")
        texts[Kind.FLAG_DISMISSED] = _("The flag on your change to %(object)s was dismissed.")
    text = texts.get(kind, _("Something happened to %(object)s in review."))
    return text % values


def url(notification):
    """Where ``notification`` leads: its changeset, or My contributions. Viewing that
    page marks it read (``mark_read_on``).
    """
    if notification.changeset_id is not None:
        return reverse("moderation:detail", args=[notification.changeset_id])
    return reverse("moderation:mine")


def visible(user):
    """``user``'s notifications that can be shown: a tier change's, or one on a
    changeset whose model still exists (one whose model is gone can't be named).
    """
    return Notification.objects.filter(recipient=user).filter(
        Q(changeset__isnull=True) | Q(changeset__content_type__in=root_content_types())
    )


def unread(user):
    """``user``'s unread notifications, of those that can be shown (``visible``)."""
    return visible(user).filter(read_at__isnull=True)


#: Request headers a browser sends with a speculative fetch (a prefetch or prerender),
#: which nobody has looked at yet.
PREFETCH_HEADERS = ("Sec-Purpose", "Purpose", "X-Purpose", "X-Moz")


def is_prefetch(request):
    """Whether ``request`` is a browser's prefetch or prerender, not a visit."""
    return any(
        "prefetch" in request.headers.get(header, "").lower()
        or "preview" in request.headers.get(header, "").lower()
        for header in PREFETCH_HEADERS
    )


def mark_read_on(request, changeset=None):
    """Mark the notifications the request's user has now seen read: those on
    ``changeset``, whose page they opened or acted on, or, without one, their tier
    changes (on My contributions).

    Read on seeing what they are about, not on following a link from the list, and not
    on a browser's prefetch or prerender of that page (``is_prefetch``). Someone who
    already has the page open when a notification arrives sees it read on their next
    visit to the page, or when they act on it there.
    """
    user = request.user
    if not user.is_authenticated or is_prefetch(request):
        return 0
    if changeset is None:
        return mark_read(user, Notification.objects.filter(kind__in=TIER_KINDS))
    return mark_read(user, Notification.objects.filter(changeset=changeset))


def mark_read(user, notifications=None):
    """Mark ``user``'s ``notifications`` (a queryset; all of them by default) read.

    Returns:
        How many were marked.
    """
    queryset = Notification.objects.filter(recipient=user, read_at__isnull=True)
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

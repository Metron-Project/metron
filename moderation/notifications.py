"""The review system's notifications (#704), sent through the ``notifications`` app.

One recipient each, about a changeset (its decision, a comment, a flag) or, for a tier
change, about nothing (the new tier is in ``data``). Each kind is registered with
``notifications.registry`` by ``register_kinds``, called from ``ModerationConfig.ready``.
"""

from django.contrib.contenttypes.prefetch import GenericPrefetch
from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils.translation import gettext as _, gettext_lazy

from comicsdb.models import Issue
from moderation import conf
from moderation.models import ChangeSet, Tier
from moderation.services import root_content_types
from notifications import registry, services


class Kind(models.TextChoices):
    """The review system's notification kinds: ``Notification.kind`` values."""

    APPROVED = "review.approved", gettext_lazy("Change approved")
    REJECTED = "review.rejected", gettext_lazy("Change rejected")
    REVERTED = "review.reverted", gettext_lazy("Change reverted")
    COMMENTED = "review.commented", gettext_lazy("Comment on a change")
    PROMOTED = "review.promoted", gettext_lazy("Promoted")
    DEMOTED = "review.demoted", gettext_lazy("Demoted")
    CHANGE_FLAGGED = "review.change_flagged", gettext_lazy("Change flagged")
    DECISION_FLAGGED = "review.decision_flagged", gettext_lazy("Review decision flagged")
    FLAG_UPHELD = "review.flag_upheld", gettext_lazy("Flag upheld")
    FLAG_DISMISSED = "review.flag_dismissed", gettext_lazy("Flag dismissed")


#: Kinds about a tier change; every other kind is about a changeset.
TIER_KINDS = frozenset({Kind.PROMOTED, Kind.DEMOTED})

#: Changeset targets are shown by name; issue names include their series.
TARGET_PREFETCH = GenericPrefetch(
    "content_object", [Issue.objects.select_related("series__series_type")]
)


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
    if not conf.enabled():
        return None
    data = {"tier": tier} if kind in TIER_KINDS else None
    return services.notify(recipient, kind, target=changeset, actor=actor, data=data)


def changeset_of(notification):
    """The changeset ``notification`` is about, or ``None``: a tier change's, or a row
    ``notify`` wouldn't write.
    """
    target = notification.target if notification.content_type_id is not None else None
    return target if isinstance(target, ChangeSet) else None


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
    changeset = changeset_of(notification)
    tier = notification.data.get("tier") if isinstance(notification.data, dict) else None
    # Fallbacks for rows notify() wouldn't write, so one can't break the page.
    values = {
        "actor": notification.actor.username if notification.actor else _("Someone"),
        # The tier's label ("T2: reviewer"), which says what it allows.
        "tier": Tier(tier).label if tier in Tier.values else "?",
        "object": _("a change"),
    }
    if changeset is not None:
        values["object"] = _object_name(changeset)
    # A flag's outcome, or a comment, can go to someone other than the contributor: the
    # reviewer (a flag on their decision) or anyone else in the discussion (a comment).
    on_review = changeset is not None and notification.recipient_id != changeset.contributor_id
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
    if notification.content_type_id is not None and notification.object_id is not None:
        return reverse("moderation:detail", args=[notification.object_id])
    return reverse("moderation:mine")


class ReviewKind(registry.NotificationKind):
    """A review notification kind; all are worded by ``message`` and linked by ``url``."""

    def message(self, notification):
        return message(notification)

    def url(self, notification):
        return url(notification)

    def visibility(self, user):
        """A tier change's, or one on a changeset whose model still exists (one whose
        model is gone can't be named); none while the review system is off, as the
        pages they lead to are. They come back, unread, when it is turned on again.
        """
        # Equal for every review kind, so they share one condition.
        if not conf.enabled():
            return Q(pk__in=[])
        return Q(content_type__isnull=True) | Q(
            review_changeset__content_type__in=root_content_types()
        )

    def target_queryset(self):
        return ChangeSet.objects.select_related("content_type").prefetch_related(TARGET_PREFETCH)


def register_kinds():
    """Register the review kinds with ``notifications.registry``."""
    for kind in Kind:
        if not registry.is_registered(kind.value):
            registry.register(ReviewKind(kind.value, kind.label))


def mark_read_on(request, changeset=None):
    """Mark the review notifications the request's user has now seen read: those on
    ``changeset``, whose page they opened or acted on, or, without one, their tier
    changes (on My contributions).

    Read on seeing what they are about, not on following a link from the list, and not
    on a browser's prefetch or prerender of that page. Someone who already has the page
    open when a notification arrives sees it read on their next visit to the page, or
    when they act on it there.
    """
    if changeset is None:
        return services.mark_read_on(request, kinds=TIER_KINDS)
    return services.mark_read_on(request, target=changeset)

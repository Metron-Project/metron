"""Models for the contribution review system (discussion #690)."""

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.db.models.functions import Now
from django.utils.translation import gettext_lazy as _

from moderation import conf


class Tier(models.IntegerChoices):
    """Contributor trust tiers. Thresholds are in ``moderation.conf``."""

    T0 = 0, _("T0: edits held for review")
    T1 = 1, _("T1: edits reviewed after going live")
    T2 = 2, _("T2: reviewer")
    T3 = 3, _("T3: senior reviewer")


def default_accuracy():
    return conf.get("ACCURACY_START")


class ContributorProfile(models.Model):
    """A contributor's standing: points earned, accuracy and the resulting tier.

    Created on demand by ``moderation.services.get_profile``.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="contributor_profile",
    )
    #: Earned from approved reviews; never taken away.
    points = models.PositiveIntegerField(default=0)
    #: Measures quality; penalties lower it and earning points restores it.
    accuracy = models.SmallIntegerField(default=default_accuracy)
    #: Last result of ``moderation.services.compute_tier``, saved by ``recalculate_tier``
    #: for the admin and to detect promotions and demotions. Permission checks don't use
    #: it: ``effective_tier`` computes the tier afresh.
    tier = models.PositiveSmallIntegerField(choices=Tier, default=Tier.T0)
    modified = models.DateTimeField(auto_now=True)
    created_on = models.DateTimeField(db_default=Now())

    class Meta:
        verbose_name = _("Contributor Profile")
        verbose_name_plural = _("Contributor Profiles")

    def __str__(self) -> str:
        return f"{self.user}: {self.get_tier_display()}"


class ChangeSet(models.Model):
    """One unit of review: a contributor's changes to one object.

    A *held* changeset stores a submitted form (``handler_key``, ``payload`` and
    ``files``) that is applied only when approved. A *live* changeset collects the
    history records (``history_refs``) of edits that have already been saved, so they
    can be approved or reverted together.
    """

    class Mode(models.TextChoices):
        HELD = "held", _("Held for approval")
        LIVE = "live", _("Live, awaiting review")

    class Status(models.TextChoices):
        PENDING = "pending", _("Pending")
        APPROVED = "approved", _("Approved")
        REJECTED = "rejected", _("Rejected")
        REVERTED = "reverted", _("Reverted")
        WITHDRAWN = "withdrawn", _("Withdrawn")

    contributor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="changesets"
    )
    #: The changed object's model; always set, so a held create still has a model.
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    #: The changed object; ``None`` for a held create until it is approved.
    object_id = models.PositiveIntegerField(null=True, blank=True)
    content_object = GenericForeignKey("content_type", "object_id")
    mode = models.CharField(max_length=4, choices=Mode)
    status = models.CharField(max_length=9, choices=Status, default=Status.PENDING)
    #: A Publisher, Series or Imprint change (see ``HIGH_IMPACT_MODELS``).
    high_impact = models.BooleanField(default=False)
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_changesets",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    points_awarded = models.PositiveIntegerField(default=0)
    #: Who reverted the change after it was approved (an upheld flag), and when. The
    #: ``reviewer`` is still the one who approved it.
    reverted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reverted_changesets",
    )
    reverted_at = models.DateTimeField(null=True, blank=True)

    # Held changes.
    #: ``moderation.handlers`` key of the form to replay, e.g. "issue.update".
    handler_key = models.CharField(max_length=32, blank=True)
    #: The submitted POST data, as ``{name: [values]}``.
    payload = models.JSONField(default=dict, blank=True)
    #: Uploaded files, as ``{name: storage path}``.
    files = models.JSONField(default=dict, blank=True)
    #: When the object (or a child reviewed with it) was last edited, as its newest
    #: history record's date, when the change was submitted: to detect stale changes.
    base_history_date = models.DateTimeField(null=True, blank=True)

    # Live changes.
    #: The history records this changeset covers, as ``[[history model label, id], ...]``.
    history_refs = models.JSONField(default=list, blank=True)
    #: When the first of those records was written; revert restores the state before it.
    base_date = models.DateTimeField(null=True, blank=True)

    created_on = models.DateTimeField(db_default=Now())
    modified = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_on"]
        verbose_name = _("Change Set")
        verbose_name_plural = _("Change Sets")
        indexes = [
            models.Index(
                fields=["status", "mode", "high_impact", "created_on"],
                name="changeset_queue_idx",
            ),
            models.Index(
                fields=["content_type", "object_id", "status"], name="changeset_object_idx"
            ),
        ]
        constraints = [
            # One pending held change per object.
            models.UniqueConstraint(
                fields=["content_type", "object_id"],
                condition=Q(mode="held", status="pending", object_id__isnull=False),
                name="one_pending_held_change_per_object",
            ),
            # A contributor's live edits to an object collect in one open changeset.
            models.UniqueConstraint(
                fields=["contributor", "content_type", "object_id"],
                condition=Q(mode="live", status="pending"),
                name="one_open_live_change_per_contributor_object",
            ),
        ]

    def __str__(self) -> str:
        return f"#{self.pk} {self.content_type.model} by {self.contributor} ({self.status})"

    @property
    def target(self):
        """The changed object, or ``None`` if it is gone, or its model is (a stale content
        type), where ``content_object`` would raise.
        """
        if self.content_type.model_class() is None:
            return None
        return self.content_object


class GuidelineIssue(models.Model):
    """A common problem reviewers can pick when leaving feedback, linking to the wiki."""

    title = models.CharField(max_length=100, unique=True)
    #: The editing guideline that covers it, e.g. a wiki page URL.
    url = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["title"]
        verbose_name = _("Guideline Issue")
        verbose_name_plural = _("Guideline Issues")

    def __str__(self) -> str:
        return self.title


class ReviewComment(models.Model):
    """Feedback on a changeset, shown publicly with the object's history."""

    changeset = models.ForeignKey(ChangeSet, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="review_comments",
    )
    body = models.TextField(blank=True)
    guideline = models.ForeignKey(GuidelineIssue, on_delete=models.SET_NULL, null=True, blank=True)
    created_on = models.DateTimeField(db_default=Now())

    class Meta:
        ordering = ["created_on"]
        verbose_name = _("Review Comment")
        verbose_name_plural = _("Review Comments")

    def __str__(self) -> str:
        return f"Comment by {self.author} on #{self.changeset_id}"


#: Changeset statuses a reviewer has decided.
REVIEWED_STATUSES = (
    ChangeSet.Status.APPROVED,
    ChangeSet.Status.REJECTED,
    ChangeSet.Status.REVERTED,
)


class Flag(models.Model):
    """A report that an approved change, or a review decision, was wrong."""

    class Target(models.TextChoices):
        CHANGE = "change", _("The change was wrong")
        DECISION = "decision", _("The review decision was wrong")

    changeset = models.ForeignKey(ChangeSet, on_delete=models.CASCADE, related_name="flags")
    target = models.CharField(max_length=8, choices=Target)
    #: ``SET_NULL`` so the flag outlives its reporter's account: an upheld flag explains
    #: the penalty it applied.
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="flags_raised",
    )
    reason = models.TextField()
    created_on = models.DateTimeField(db_default=Now())
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="flags_resolved",
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    #: ``None`` until resolved.
    upheld = models.BooleanField(null=True, blank=True)

    class Meta:
        ordering = ["-created_on"]
        verbose_name = _("Flag")
        verbose_name_plural = _("Flags")
        constraints = [
            # A change, or a decision, is judged once: while one flag on it is open, or
            # once one has been upheld (its penalty applied), it can't be flagged again.
            # A dismissed flag doesn't stop a new one.
            models.UniqueConstraint(
                fields=["changeset", "target"],
                condition=Q(upheld__isnull=True) | Q(upheld=True),
                name="one_open_or_upheld_flag_per_target",
            ),
        ]

    def __str__(self) -> str:
        return f"Flag on #{self.changeset_id} ({self.target})"

    @property
    def is_open(self) -> bool:
        return self.upheld is None

    def clean(self) -> None:
        """A flag reports an approved change, or a decision a reviewer has made.

        Checked only when the flag is filed: the changeset's status can change afterwards
        (e.g. an approved change is reverted), and the flag still stands.
        """
        super().clean()
        if not self._state.adding or self.changeset_id is None:
            return
        # The admin can't validate one_open_or_upheld_flag_per_target itself: its
        # condition is on ``upheld``, which the admin form doesn't include.
        standing = Flag.objects.filter(changeset_id=self.changeset_id, target=self.target)
        if standing.filter(Q(upheld__isnull=True) | Q(upheld=True)).exists():
            raise ValidationError(
                {"target": _("This is already flagged, or a flag on it has been upheld.")}
            )
        status = self.changeset.status
        if self.target == self.Target.CHANGE and status != ChangeSet.Status.APPROVED:
            raise ValidationError(
                {"changeset": _("Only an approved change can be flagged as wrong.")}
            )
        if self.target == self.Target.DECISION and status not in REVIEWED_STATUSES:
            raise ValidationError(
                {"changeset": _("Only a reviewed change's decision can be flagged as wrong.")}
            )


class ScoreEvent(models.Model):
    """A ledger entry for a change to a contributor's points or accuracy."""

    class Reason(models.TextChoices):
        APPROVED = "approved", _("Review approved")
        REJECTED = "rejected", _("Review rejected")
        REVERTED = "reverted", _("Review reverted")
        FLAGGED_CHANGE = "flagged_change", _("Approved change flagged as wrong")
        FLAGGED_DECISION = "flagged_decision", _("Review decision flagged as wrong")
        PENALTY_REVERSED = "penalty_reversed", _("Penalty reversed by an upheld flag")
        ACCURACY_BONUS = "accuracy_bonus", _("Accuracy bonus for points earned")
        ADJUSTMENT = "adjustment", _("Manual adjustment")

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="score_events"
    )
    changeset = models.ForeignKey(
        ChangeSet,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="score_events",
    )
    reason = models.CharField(max_length=16, choices=Reason)
    points_delta = models.IntegerField(default=0)
    accuracy_delta = models.IntegerField(default=0)
    created_on = models.DateTimeField(db_default=Now())

    class Meta:
        ordering = ["-created_on"]
        verbose_name = _("Score Event")
        verbose_name_plural = _("Score Events")

    def __str__(self) -> str:
        return f"{self.user}: {self.get_reason_display()}"


class Notification(models.Model):
    """An in-app notice to one user about the review system: their change was decided
    or commented on, their tier changed, or their change or review was flagged.

    Stores what happened, not its text: ``moderation.notifications.message`` words it in
    the reader's language when shown.
    """

    class Kind(models.TextChoices):
        APPROVED = "approved", _("Change approved")
        REJECTED = "rejected", _("Change rejected")
        REVERTED = "reverted", _("Change reverted")
        COMMENTED = "commented", _("Comment on a change")
        PROMOTED = "promoted", _("Promoted")
        DEMOTED = "demoted", _("Demoted")
        CHANGE_FLAGGED = "change_flagged", _("Change flagged")
        DECISION_FLAGGED = "decision_flagged", _("Review decision flagged")
        FLAG_UPHELD = "flag_upheld", _("Flag upheld")
        FLAG_DISMISSED = "flag_dismissed", _("Flag dismissed")

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="review_notifications"
    )
    kind = models.CharField(max_length=16, choices=Kind)
    #: The changeset it is about; ``None`` for a tier change.
    changeset = models.ForeignKey(
        ChangeSet,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="notifications",
    )
    #: Who did it (the reviewer, commenter, ...), if anyone.
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    #: The new tier, for a promotion or demotion.
    tier = models.PositiveSmallIntegerField(choices=Tier, null=True, blank=True)
    created_on = models.DateTimeField(db_default=Now())
    read_at = models.DateTimeField(null=True, blank=True)
    #: When it went out in an email digest, if it has.
    emailed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_on", "-pk"]
        verbose_name = _("Review Notification")
        verbose_name_plural = _("Review Notifications")
        indexes = [
            models.Index(fields=["recipient", "read_at"], name="notification_unread_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.recipient}: {self.get_kind_display()}"

    @property
    def is_read(self) -> bool:
        return self.read_at is not None

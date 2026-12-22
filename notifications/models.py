from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.db.models.functions import Now
from django.utils.translation import gettext_lazy as _


class Notification(models.Model):
    """An in-app notice to one user that something happened, e.g. their change was
    approved, or an article they watch was edited.

    Stores what happened, not its text: the registered ``NotificationKind`` for ``kind``
    words it in the reader's language when shown (see ``notifications.registry``).
    """

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications"
    )
    #: What happened: a registered kind's key, namespaced by its source, e.g.
    #: ``review.approved``.
    kind = models.CharField(max_length=50)
    #: Who did it (the reviewer, the editor, ...), if anyone.
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    #: What it is about, if anything: e.g. a changeset. Not deleted with it unless its
    #: model has a ``GenericRelation`` to this one (or deletes them itself).
    content_type = models.ForeignKey(
        ContentType, on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    object_id = models.PositiveBigIntegerField(null=True, blank=True)
    target = GenericForeignKey("content_type", "object_id")
    #: Anything else its kind needs to word it, e.g. a review notice's new tier.
    data = models.JSONField(default=dict, blank=True)
    created_on = models.DateTimeField(db_default=Now())
    read_at = models.DateTimeField(null=True, blank=True)
    #: When it went out in an email digest, if it has.
    emailed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_on", "-pk"]
        verbose_name = _("Notification")
        verbose_name_plural = _("Notifications")
        indexes = [
            models.Index(fields=["recipient", "read_at"], name="notif_recipient_read_idx"),
            models.Index(fields=["content_type", "object_id"], name="notification_target_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.recipient}: {self.kind}"

    @property
    def is_read(self) -> bool:
        return self.read_at is not None

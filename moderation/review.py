"""Review decisions on live changesets: approve, revert and comment."""

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from moderation import conf, diff, files, revert, scoring
from moderation.models import ChangeSet, ReviewComment, ScoreEvent
from moderation.services import can_review, can_review_model


class ReviewError(Exception):
    """The review action was refused; the message says why, for the reviewer."""


class StaleReviewError(ReviewError):
    """The contributor has changed more since the reviewer loaded the changeset."""


def _lock_for_review(changeset, reviewer, seen_refs):
    """Lock ``changeset`` and check ``reviewer`` may still decide it.

    ``seen_refs`` is how many history records the reviewer saw, so a decision is never
    made on edits added since they loaded the page.
    """
    # The changed object's row first, then the changeset's: the order an edit takes them
    # in (it saves the object, then adds its history to the changeset), so a review and
    # an edit of the same object can't deadlock.
    model = changeset.content_type.model_class()
    if model is not None and changeset.object_id is not None:
        list(model._base_manager.select_for_update().filter(pk=changeset.object_id).values("pk"))
    # of=("self",): only the changeset's row. Joined rows would be locked too, and the
    # content type row is shared by every changeset (and other rows) of the model.
    locked = (
        ChangeSet.objects.select_for_update(of=("self",))
        .select_related("content_type")
        .get(pk=changeset.pk)
    )
    if locked.status != ChangeSet.Status.PENDING:
        raise ReviewError(_("This change has already been reviewed."))
    if not can_review(reviewer, locked):
        raise ReviewError(_("You can't review this change."))
    if locked.mode != ChangeSet.Mode.LIVE:
        raise ReviewError(_("Only live changes can be approved or reverted here."))
    if seen_refs is not None and seen_refs != len(locked.history_refs):
        raise StaleReviewError(
            _("The contributor has made more changes since you opened this page. Review them too.")
        )
    return locked


def _close(changeset, reviewer, status, points=0):
    changeset.status = status
    changeset.reviewer = reviewer
    changeset.reviewed_at = timezone.now()
    changeset.points_awarded = points
    changeset.save(
        update_fields=["status", "reviewer", "reviewed_at", "points_awarded", "modified"]
    )


def approve(changeset, reviewer, seen_refs=None):
    """Approve a live changeset and award its contributor the points it earns.

    Returns:
        The points awarded.
    """
    with transaction.atomic():
        locked = _lock_for_review(changeset, reviewer, seen_refs)
        objects = diff.object_changes(locked)
        points = scoring.score_changes(locked, objects)
        scoring.award_points(locked.contributor, points, locked)
        _close(locked, reviewer, ChangeSet.Status.APPROVED, points)
        # The files the change replaced or deleted were kept in case of a revert.
        files.cleanup(objects, approved=True)
    changeset.refresh_from_db()
    return points


def revert_changeset(changeset, reviewer, seen_refs=None):
    """Undo a live changeset (see ``moderation.revert``), costing its contributor accuracy.

    Returns:
        Warnings about anything that couldn't be put back exactly.

    Raises:
        ReviewError: The changeset can't be reviewed, or reverted.
    """
    with transaction.atomic():
        locked = _lock_for_review(changeset, reviewer, seen_refs)
        objects = diff.object_changes(locked)
        try:
            warnings = revert.revert(locked, reviewer, objects)
        except revert.RevertRefusedError as exc:
            raise ReviewError(str(exc)) from exc
        # Files the change uploaded, now replaced by the restored ones.
        files.cleanup(objects, approved=False)
        scoring.penalize(
            locked.contributor,
            ScoreEvent.Reason.REVERTED,
            conf.get("PENALTY_REJECTED"),
            locked,
        )
        _close(locked, reviewer, ChangeSet.Status.REVERTED)
    changeset.refresh_from_db()
    return warnings


def can_view(user, changeset):
    """Reviewers of the changeset's model, and its contributor, can see and comment on it."""
    if not user.is_authenticated:
        return False
    if user.pk == changeset.contributor_id or user.is_superuser:
        return True
    model = changeset.content_type.model_class()
    return model is not None and can_review_model(user, model)


def add_comment(changeset, author, body, guideline=None):
    """Add a review comment to ``changeset``."""
    if not body.strip() and guideline is None:
        raise ReviewError(_("Write a comment or pick a guideline."))
    return ReviewComment.objects.create(
        changeset=changeset, author=author, body=body.strip(), guideline=guideline
    )

"""Review decisions on live changesets: approve, revert and comment."""

from contextlib import contextmanager

from django.db import DatabaseError, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from moderation import conf, diff, files, live, revert, scoring
from moderation.models import ChangeSet, ReviewComment, ScoreEvent
from moderation.services import can_review, can_review_model


class ReviewError(Exception):
    """The review action was refused; the message says why, for the reviewer."""


class StaleReviewError(ReviewError):
    """The contributor has changed more since the reviewer loaded the changeset."""


def _stale():
    return StaleReviewError(
        _("The contributor has made more changes since you opened this page. Review them too.")
    )


def _check_reviewable(changeset, reviewer):
    if changeset.status != ChangeSet.Status.PENDING:
        raise ReviewError(_("This change has already been reviewed."))
    if not can_review(reviewer, changeset):
        raise ReviewError(_("You can't review this change."))
    if changeset.mode != ChangeSet.Mode.LIVE:
        raise ReviewError(_("Only live changes can be approved or reverted here."))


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
    _check_reviewable(locked, reviewer)
    if seen_refs is not None and seen_refs != len(locked.history_refs):
        raise _stale()
    return locked


def _lock_objects(changeset):
    """Lock the rows of every object ``changeset`` changed, in the order an edit writes
    them: the root object, then its children (credits, variants, attributions), then
    the rest by model label; each model's rows by pk.

    A revert writes all of them, so locking them before any write keeps it from
    deadlocking with an edit of the same objects, or with another review.
    """
    root_model = changeset.content_type.model_class()
    pks_by_model = {}
    for history_model, ids in diff.load_refs(changeset).items():
        model = history_model.instance_type
        pk_attname = model._meta.pk.attname
        pks = history_model.objects.filter(pk__in=ids).values_list(pk_attname, flat=True)
        pks_by_model.setdefault(model, set()).update(pks)
    groups = []
    if root_model is not None and changeset.object_id is not None:
        groups.append((root_model, {changeset.object_id}))
        if root_model in pks_by_model:
            pks_by_model[root_model].discard(changeset.object_id)
    children = list(live.CHILD_MODELS)

    def order(model):
        label = model._meta.label_lower
        return (children.index(label) if label in children else len(children), label)

    groups.extend((model, pks_by_model[model]) for model in sorted(pks_by_model, key=order))
    for model, pks in groups:
        if pks:
            rows = model._base_manager.select_for_update().filter(pk__in=pks)
            list(rows.order_by("pk").values_list("pk", flat=True))


def _reviewable_now(changeset, reviewer):
    """A fresh, unlocked copy of ``changeset``, once checked that ``reviewer`` may decide
    it: checked before any lock is taken, so someone who can't review it can't lock the
    rows it touched. Checked again once locked (``_lock_for_review``).
    """
    current = ChangeSet.objects.select_related("content_type").get(pk=changeset.pk)
    _check_reviewable(current, reviewer)
    return current


def _close(changeset, reviewer, status, points=0):
    changeset.status = status
    changeset.reviewer = reviewer
    changeset.reviewed_at = timezone.now()
    changeset.points_awarded = points
    changeset.save(
        update_fields=["status", "reviewer", "reviewed_at", "points_awarded", "modified"]
    )


@contextmanager
def _lock_conflicts_reported():
    """Turn a lock conflict (a deadlock, a serialization failure) into a ``ReviewError``.

    A decision locks the object, the changeset and the contributor's profile, and a
    revert's signals update related rows too (a reprint's other issue, an issue's
    characters, ...), which a concurrent edit or review may hold, so a deadlock can't be
    ruled out. It isn't a clash with the data: the reviewer can just retry.
    """
    try:
        yield
    except DatabaseError as exc:
        if not revert.is_lock_conflict(exc):
            raise
        raise ReviewError(
            _("Someone else was saving related records at the same moment. Try again.")
        ) from exc


def approve(changeset, reviewer, seen_refs=None):
    """Approve a live changeset and award its contributor the points it earns.

    Returns:
        The points awarded.

    Raises:
        ReviewError: The changeset can't be reviewed, or another save locked the same
            rows at the same moment (try again).
    """
    with _lock_conflicts_reported(), transaction.atomic():
        _reviewable_now(changeset, reviewer)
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
        ReviewError: The changeset can't be reviewed, or reverted, or another save
            locked the same rows at the same moment (try again).
    """
    with _lock_conflicts_reported(), transaction.atomic():
        current = _reviewable_now(changeset, reviewer)
        # Every object the revert writes, before the changeset's row, so the order is
        # the same as an edit's: objects, then changeset.
        _lock_objects(current)
        locked = _lock_for_review(changeset, reviewer, seen_refs)
        if locked.history_refs != current.history_refs:
            # Edits added since the objects were locked may have touched others, which
            # can't be locked now without reversing that order.
            raise _stale()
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

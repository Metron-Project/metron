"""Review decisions: approve, revert (live changes), reject and withdraw (held changes),
and comment; and reverting an approved change once a flag on it is upheld.
"""

from contextlib import contextmanager

from django.contrib.auth import get_user_model
from django.db import DatabaseError, transaction
from django.db.models import F
from django.utils import timezone
from django.utils.translation import gettext as _

from moderation import conf, diff, files, held, live, notifications, revert, scoring
from moderation.models import REVIEWED_STATUSES, ChangeSet, ReviewComment, ScoreEvent, Tier
from moderation.services import (
    can_review,
    can_review_model,
    effective_tier,
    tier_from_scores,
)


class ReviewError(Exception):
    """The review action was refused; the message says why, for the reviewer."""


class StaleReviewError(ReviewError):
    """The contributor has changed more since the reviewer loaded the changeset."""


def _stale():
    return StaleReviewError(
        _("The contributor has made more changes since you opened this page. Review them too.")
    )


def _check_reviewable(changeset, reviewer, mode=None):
    """Check ``reviewer`` may decide ``changeset`` now; ``mode`` is the only mode the
    decision applies to, if it doesn't apply to both.
    """
    if changeset.status != ChangeSet.Status.PENDING:
        raise ReviewError(_("This change has already been reviewed."))
    if not can_review(reviewer, changeset):
        raise ReviewError(_("You can't review this change."))
    if mode is not None and changeset.mode != mode:
        if mode == ChangeSet.Mode.LIVE:
            raise ReviewError(_("Only live changes can be reverted."))
        raise ReviewError(_("Only held changes can be rejected."))


def _lock_for_review(changeset, reviewer, seen_refs, mode=None):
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
    _check_reviewable(locked, reviewer, mode)
    if (
        locked.mode == ChangeSet.Mode.LIVE
        and seen_refs is not None
        and seen_refs != len(locked.history_refs)
    ):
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


def _lock_held_objects(changeset):
    """Lock the rows of the object a held change edits and of its children
    (``held.lock_object``), in the order ``_lock_objects`` takes them.
    """
    model = changeset.content_type.model_class()
    if model is not None and changeset.object_id is not None:
        held.lock_object(model, changeset.object_id)


def _reviewable_now(changeset, reviewer, mode=None):
    """A fresh, unlocked copy of ``changeset``, once checked that ``reviewer`` may decide
    it: checked before any lock is taken, so someone who can't review it can't lock the
    rows it touched. Checked again once locked (``_lock_for_review``).
    """
    current = ChangeSet.objects.select_related("content_type").get(pk=changeset.pk)
    _check_reviewable(current, reviewer, mode)
    return current


#: The notification a decision sends its contributor.
DECISION_KINDS = {
    ChangeSet.Status.APPROVED: notifications.Kind.APPROVED,
    ChangeSet.Status.REJECTED: notifications.Kind.REJECTED,
    ChangeSet.Status.REVERTED: notifications.Kind.REVERTED,
}


def _close(changeset, reviewer, status, points=0):
    changeset.status = status
    changeset.reviewer = reviewer
    changeset.reviewed_at = timezone.now()
    changeset.points_awarded = points
    changeset.save(
        update_fields=["status", "reviewer", "reviewed_at", "points_awarded", "modified"]
    )
    # In the decision's transaction, so it is rolled back with it.
    notifications.notify(
        changeset.contributor, DECISION_KINDS[status], changeset=changeset, actor=reviewer
    )


@contextmanager
def lock_conflicts_reported():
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
    """Approve a changeset and award its contributor the points it earns.

    A held change is applied first (see ``_approve_held``).

    Returns:
        The points awarded.

    Raises:
        ReviewError: The changeset can't be reviewed, a held change can't be applied, or
            another save locked the same rows at the same moment (try again).
    """
    # The uploads a held change's replay stores: storing them isn't rolled back with the
    # transaction, so they are deleted if it is.
    saved_files = []
    try:
        with lock_conflicts_reported(), transaction.atomic():
            current = _reviewable_now(changeset, reviewer)
            if current.mode == ChangeSet.Mode.HELD:
                points = _approve_held(changeset, reviewer, saved_files)
            else:
                points = _approve_live(changeset, reviewer, seen_refs)
    except BaseException:
        held.delete_saved_files(saved_files)
        raise
    changeset.refresh_from_db()
    return points


def _approve_live(changeset, reviewer, seen_refs):
    locked = _lock_for_review(changeset, reviewer, seen_refs, ChangeSet.Mode.LIVE)
    objects = diff.object_changes(locked)
    points = scoring.score_changes(locked, objects)
    scoring.award_points(locked.contributor, points, locked)
    _close(locked, reviewer, ChangeSet.Status.APPROVED, points)
    # The files the change replaced or deleted were kept in case of a revert.
    files.cleanup(objects, approved=True)
    return points


def _approve_held(changeset, reviewer, saved_files):
    """Apply a held change as its contributor (``held.apply``), then score it like a live
    one, from the history records the replay wrote.

    Refused if the object has been edited since the change was submitted: the form was
    filled in against values that have changed, and saving it would undo that edit.
    """
    # The object's row, then its children's (credits, variants, attributions, which the
    # API writes on their own), then the changeset's: so no edit of any of them can commit
    # between the staleness check and the replay.
    _lock_held_objects(changeset)
    locked = _lock_for_review(changeset, reviewer, None, ChangeSet.Mode.HELD)
    if (problem := held.stale_problem(locked)) is not None:
        raise ReviewError(problem)
    try:
        held.apply(locked, saved_files)
    except held.HeldChangeError as exc:
        raise ReviewError(str(exc)) from exc
    objects = diff.object_changes(locked)
    points = scoring.score_changes(locked, objects)
    scoring.award_points(locked.contributor, points, locked)
    _close(locked, reviewer, ChangeSet.Status.APPROVED, points)
    held.delete_files(locked)
    return points


def revert_changeset(changeset, reviewer, seen_refs=None):
    """Undo a live changeset (see ``moderation.revert``), costing its contributor accuracy.

    Returns:
        Warnings about anything that couldn't be put back exactly.

    Raises:
        ReviewError: The changeset can't be reviewed, or reverted, or another save
            locked the same rows at the same moment (try again).
    """
    with lock_conflicts_reported(), transaction.atomic():
        current = _reviewable_now(changeset, reviewer, ChangeSet.Mode.LIVE)
        # Every object the revert writes, before the changeset's row, so the order is
        # the same as an edit's: objects, then changeset.
        _lock_objects(current)
        locked = _lock_for_review(changeset, reviewer, seen_refs, ChangeSet.Mode.LIVE)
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


def can_revert_approved(changeset):
    """Whether ``changeset`` is an approved change that ``revert_approved`` can try to
    undo: live, or held and applied, so it has the history records it wrote.
    """
    return (
        changeset.status == ChangeSet.Status.APPROVED
        and bool(changeset.history_refs)
        and changeset.content_type.model_class() is not None
    )


def revert_approved(changeset, user):
    """Undo an approved change (see ``moderation.revert``), live or held, e.g. once a
    flag on it is upheld. Costs nothing here: the flag carries the penalty. The
    changeset keeps its reviewer, who approved it, and its points, which are never
    taken away; ``user`` is recorded as ``reverted_by``.

    Must run inside the caller's transaction, which it locks the changed objects and the
    changeset in, in the order a review does.

    Returns:
        Warnings about anything that couldn't be put back exactly.

    Raises:
        ReviewError: It isn't an approved change with anything to revert, or it can't be
            reverted (another edit has changed the same fields since, ...).
    """
    current = ChangeSet.objects.select_related("content_type").get(pk=changeset.pk)
    if not can_revert_approved(current):
        raise ReviewError(_("Only an approved change can be reverted."))
    _lock_objects(current)
    locked = (
        ChangeSet.objects.select_for_update(of=("self",))
        .select_related("content_type")
        .get(pk=changeset.pk)
    )
    if locked.status != ChangeSet.Status.APPROVED:
        raise ReviewError(_("Only an approved change can be reverted."))
    objects = diff.object_changes(locked)
    try:
        warnings = revert.revert(locked, user, objects)
    except revert.RevertRefusedError as exc:
        raise ReviewError(str(exc)) from exc
    # The files it replaced were deleted when it was approved (a restored image warns
    # about that); those it uploaded are now unused.
    files.cleanup(objects, approved=False)
    locked.status = ChangeSet.Status.REVERTED
    locked.reverted_by = user
    locked.reverted_at = timezone.now()
    locked.save(update_fields=["status", "reverted_by", "reverted_at", "modified"])
    notifications.notify(
        locked.contributor, notifications.Kind.REVERTED, changeset=locked, actor=user
    )
    changeset.refresh_from_db()
    return warnings


def reject(changeset, reviewer, body, guideline=None):
    """Reject a held change, with a comment saying why, costing its contributor accuracy.

    Nothing was saved, so there is nothing to undo; its stored files are deleted.

    A change that can't be approved as it stands (``held.describe`` finds problems) costs
    nothing: what it edits has been edited or deleted since, its data no longer
    validates against data saved since, or an upload is missing, none of which the
    contributor could help.

    Raises:
        ReviewError: There is no comment, or the changeset can't be reviewed.
    """
    if not body.strip() and guideline is None:
        raise ReviewError(_("Say why it is rejected: write a comment or pick a guideline."))
    with lock_conflicts_reported(), transaction.atomic():
        _reviewable_now(changeset, reviewer, ChangeSet.Mode.HELD)
        # As approving does, so what describe finds can't change while it looks.
        _lock_held_objects(changeset)
        locked = _lock_for_review(changeset, reviewer, None, ChangeSet.Mode.HELD)
        # The rejection's own notification says it; not a comment notification too.
        add_comment(locked, reviewer, body, guideline, notify=False)
        # Checked with the object's and its children's rows locked.
        if not held.describe(locked).problems:
            scoring.penalize(
                locked.contributor,
                ScoreEvent.Reason.REJECTED,
                conf.get("PENALTY_REJECTED"),
                locked,
            )
        _close(locked, reviewer, ChangeSet.Status.REJECTED)
        held.delete_files(locked)
    changeset.refresh_from_db()


def can_withdraw(user, changeset):
    """A held change waiting for review can be withdrawn by its contributor."""
    return (
        user.is_authenticated
        and user.pk == changeset.contributor_id
        and changeset.mode == ChangeSet.Mode.HELD
        and changeset.status == ChangeSet.Status.PENDING
    )


def withdraw(changeset, user):
    """Withdraw a held change: its contributor no longer wants it applied. No penalty.

    Raises:
        ReviewError: ``user`` isn't its contributor, or it isn't a held change waiting
            for review.
    """
    with lock_conflicts_reported(), transaction.atomic():
        locked = ChangeSet.objects.select_for_update(of=("self",)).get(pk=changeset.pk)
        if locked.status != ChangeSet.Status.PENDING:
            raise ReviewError(_("This change has already been reviewed."))
        if locked.mode != ChangeSet.Mode.HELD:
            raise ReviewError(_("Only held changes can be withdrawn."))
        if not can_withdraw(user, locked):
            raise ReviewError(_("Only its contributor can withdraw a held change."))
        locked.status = ChangeSet.Status.WITHDRAWN
        locked.save(update_fields=["status", "modified"])
        held.delete_files(locked)
    changeset.refresh_from_db()


def can_comment(user, changeset, tier=None):
    """Reviewers of the changeset's model, and its contributor, can comment on it.

    ``tier`` is ``user``'s ``effective_tier``, if the caller has it already.
    """
    if not user.is_authenticated:
        return False
    if user.pk == changeset.contributor_id or user.is_superuser:
        return True
    model = changeset.content_type.model_class()
    return model is not None and can_review_model(user, model, tier)


def can_view(user, changeset, tier=None):
    """Whoever may comment on the changeset (``can_comment``), and its reviewer, can see
    it: a reviewer keeps seeing what they decided, e.g. once a flag on the decision has
    cost them their tier.

    Once it has been reviewed, so can anyone who may flag it (T1 and up, see
    ``moderation.flags``), without commenting. ``tier`` is ``user``'s ``effective_tier``,
    if the caller has it already: e.g. a page checking many changesets.
    """
    if can_comment(user, changeset, tier):
        return True
    if not user.is_authenticated:
        return False
    if changeset.reviewer_id is not None and user.pk == changeset.reviewer_id:
        return True
    if changeset.status not in REVIEWED_STATUSES:
        return False
    return (effective_tier(user) if tier is None else tier) >= Tier.T1


def _comment_recipients(changeset, author):
    """Who to tell about ``author``'s comment on ``changeset``: everyone in its
    discussion, i.e. its contributor, whoever decided it (its reviewer) or reverted it,
    and whoever has commented on it.

    Leaves out ``author``, inactive accounts, and anyone who can no longer open it
    (``can_view``), e.g. a reviewer since demoted below the tier that reviews it. Who
    decided or reverted it is read from the database, so a ``changeset`` loaded before
    it was decided still reaches them.
    """
    pks = set(
        ChangeSet.objects.filter(pk=changeset.pk)
        .values_list("contributor", "reviewer", "reverted_by")
        .get()
    )
    pks.update(changeset.comments.values_list("author", flat=True))
    pks.discard(None)
    pks.discard(author.pk)
    users = (
        get_user_model()
        .objects.filter(pk__in=pks, is_active=True)
        .annotate(
            review_points=F("contributor_profile__points"),
            review_accuracy=F("contributor_profile__accuracy"),
        )
        .order_by("pk")
    )
    # Each one's tier from the scores fetched with them: no query per user.
    return [
        user
        for user in users
        if can_view(
            user, changeset, tier_from_scores(user, user.review_points, user.review_accuracy)
        )
    ]


def add_comment(changeset, author, body, guideline=None, *, notify=True):
    """Add a review comment to ``changeset``, telling everyone else in its discussion
    (``_comment_recipients``), unless ``notify`` is false.
    """
    if not body.strip() and guideline is None:
        raise ReviewError(_("Write a comment or pick a guideline."))
    comment = ReviewComment.objects.create(
        changeset=changeset, author=author, body=body.strip(), guideline=guideline
    )
    if notify:
        for recipient in _comment_recipients(changeset, author):
            notifications.notify(
                recipient,
                notifications.Kind.COMMENTED,
                changeset=changeset,
                actor=author,
            )
    return comment

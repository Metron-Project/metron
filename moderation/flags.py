"""Flags: reporting an approved change, or a review decision, as wrong, and resolving the
report.

T1 contributors and up may flag; T3 contributors and site admins resolve flags. An
upheld flag costs accuracy: the contributor's (``PENALTY_FLAGGED_CHANGE``) for a wrong
change, the reviewer's (``PENALTY_FLAGGED_DECISION``) for a wrong decision. A wrong
rejection or revert also gives the contributor back the accuracy it cost them, and a
wrong change that was approved can be reverted with it.
"""

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from moderation import conf, review, scoring
from moderation.models import REVIEWED_STATUSES, ChangeSet, Flag, ReviewComment, ScoreEvent, Tier
from moderation.services import effective_tier, root_content_types


class FlagError(Exception):
    """The flag was refused; the message says why, for the user."""


def can_flag(user):
    """Whether ``user`` may flag changes at all: T1 and up, when moderation is on."""
    if not conf.enabled() or not user.is_authenticated:
        return False
    return user.is_superuser or effective_tier(user) >= Tier.T1


def flaggable_targets(user, changeset):
    """What of ``changeset`` ``user`` may flag as wrong now: a list of ``Flag.Target``.

    - The change, once approved, unless it is the user's own.
    - The review decision, once made, unless the user made it or is the contributor of
      an approved change (who has nothing to appeal). A change reverted by an upheld
      flag was still approved: its reviewer's decision was to approve it, so its
      contributor can't appeal that either.

    Neither while a flag on it is open, or once one has been upheld.
    """
    if not can_flag(user):
        return []
    standing = set(
        Flag.objects.filter(changeset=changeset)
        .exclude(upheld=False)
        .values_list("target", "upheld")
    )
    taken = {target for target, _upheld in standing}
    targets = []
    is_contributor = user.pk == changeset.contributor_id
    # A change flag can only be filed on an approved change, so one upheld on a reverted
    # changeset means it was approved, then reverted with the flag.
    was_approved = changeset.status == ChangeSet.Status.APPROVED or (
        changeset.status == ChangeSet.Status.REVERTED and (Flag.Target.CHANGE, True) in standing
    )
    if (
        changeset.status == ChangeSet.Status.APPROVED
        and not is_contributor
        and Flag.Target.CHANGE not in taken
    ):
        targets.append(Flag.Target.CHANGE)
    if (
        changeset.status in REVIEWED_STATUSES
        and changeset.reviewer_id is not None
        and user.pk != changeset.reviewer_id
        and not (is_contributor and was_approved)
        and Flag.Target.DECISION not in taken
    ):
        targets.append(Flag.Target.DECISION)
    return targets


def file_flag(changeset, reporter, target, reason):
    """Flag ``changeset``'s change or decision (``target``) as wrong.

    Raises:
        FlagError: ``reporter`` can't flag it, or gave no reason.
    """
    reason = reason.strip()
    if not reason:
        raise FlagError(_("Say what is wrong."))
    try:
        with transaction.atomic():
            # Locked, so its status can't change between the check and the flag.
            locked = ChangeSet.objects.select_for_update(of=("self",)).get(pk=changeset.pk)
            if target not in flaggable_targets(reporter, locked):
                raise FlagError(_("You can't flag this."))
            return Flag.objects.create(
                changeset=locked, target=target, reporter=reporter, reason=reason
            )
    except IntegrityError as exc:
        # Someone else flagged the same thing at the same moment.
        raise FlagError(_("This has already been flagged.")) from exc


def can_resolve(user, flag):
    """Whether ``user`` may resolve ``flag``: site admins and T3 contributors, unless
    they are party to it (its reporter, or the changeset's contributor or reviewer).
    """
    if not conf.enabled() or not user.is_authenticated or not flag.is_open:
        return False
    changeset = flag.changeset
    involved = {flag.reporter_id, changeset.contributor_id, changeset.reviewer_id}
    if user.pk in involved:
        return False
    return user.is_superuser or effective_tier(user) >= Tier.T3


def can_resolve_any(user):
    """Whether ``user`` resolves flags, i.e. sees the flag queue."""
    if not conf.enabled() or not user.is_authenticated:
        return False
    return user.is_superuser or effective_tier(user) >= Tier.T3


def resolvable_flags(user):
    """The open flags ``user`` may resolve (see ``can_resolve``).

    Flags on changesets of the reviewed models only: one whose model no longer exists
    can't be shown or reverted.
    """
    flags = Flag.objects.filter(
        upheld__isnull=True, changeset__content_type__in=root_content_types()
    )
    if not can_resolve_any(user):
        return flags.none()
    return (
        flags.exclude(reporter=user)
        .exclude(changeset__contributor=user)
        .exclude(changeset__reviewer=user)
    )


def can_revert(flag):
    """Whether upholding ``flag`` can also revert its change: a flag on the change, while
    it is still approved.
    """
    return flag.target == Flag.Target.CHANGE and review.can_revert_approved(flag.changeset)


def _apply_penalties(flag, changeset):
    if flag.target == Flag.Target.CHANGE:
        scoring.penalize(
            changeset.contributor,
            ScoreEvent.Reason.FLAGGED_CHANGE,
            conf.get("PENALTY_FLAGGED_CHANGE"),
            changeset,
        )
        return
    if changeset.reviewer is not None:
        scoring.penalize(
            changeset.reviewer,
            ScoreEvent.Reason.FLAGGED_DECISION,
            conf.get("PENALTY_FLAGGED_DECISION"),
            changeset,
        )
    # A wrong rejection or revert shouldn't have cost the contributor anything. A
    # rejection that cost nothing (a stale change) has nothing to give back.
    scoring.reverse_penalties(
        changeset.contributor,
        changeset,
        (ScoreEvent.Reason.REJECTED, ScoreEvent.Reason.REVERTED),
    )


def _comment(flag, resolver, upheld, reverted, note):
    if upheld:
        lines = [_("Flag upheld: %(target)s.") % {"target": flag.get_target_display().lower()}]
        if reverted:
            lines.append(_("The change has been reverted."))
    else:
        lines = [_("Flag dismissed: %(target)s.") % {"target": flag.get_target_display().lower()}]
    if note.strip():
        lines.append(note.strip())
    ReviewComment.objects.create(changeset=flag.changeset, author=resolver, body="\n".join(lines))


def resolve(flag, resolver, *, upheld, note="", revert=False):
    """Uphold or dismiss ``flag``. Upholding applies its penalties (see the module
    docstring) and, with ``revert``, reverts the approved change it reports.

    The resolution is added to the changeset's comments, with ``note``.

    Returns:
        Warnings from the revert about anything that couldn't be put back exactly.

    Raises:
        FlagError: ``resolver`` can't resolve it, it has been resolved already, or the
            revert was refused (nothing is changed then).
    """
    if revert and not upheld:
        raise FlagError(_("Only an upheld flag can revert the change."))
    if revert and flag.target != Flag.Target.CHANGE:
        # Upholding a decision flag penalizes the reviewer, not the contributor: undoing
        # the contributor's edit takes a flag on the change, which carries its penalty.
        raise FlagError(_("Only a flag on the change can revert it."))
    warnings = []
    try:
        with review.lock_conflicts_reported(), transaction.atomic():
            current = Flag.objects.select_related("changeset__content_type").get(pk=flag.pk)
            if not can_resolve(resolver, current):
                raise FlagError(_("You can't resolve this flag."))
            changeset = current.changeset
            if revert:
                # Objects and changeset first, in the order a review locks them.
                warnings = review.revert_approved(changeset, resolver)
            locked = Flag.objects.select_for_update(of=("self",)).get(pk=flag.pk)
            if not locked.is_open:
                raise FlagError(_("This flag has already been resolved."))
            locked.upheld = upheld
            locked.resolved_by = resolver
            locked.resolved_at = timezone.now()
            locked.save(update_fields=["upheld", "resolved_by", "resolved_at"])
            changeset = ChangeSet.objects.select_related("contributor", "reviewer").get(
                pk=changeset.pk
            )
            if upheld:
                _apply_penalties(locked, changeset)
            _comment(locked, resolver, upheld, revert, note)
    except review.ReviewError as exc:
        raise FlagError(str(exc)) from exc
    flag.refresh_from_db()
    return warnings

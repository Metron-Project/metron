"""Flags: reporting an approved change, or a review decision, as wrong, and resolving the
report.

T1 contributors and up may flag; T3 contributors and site admins resolve flags. An
upheld flag costs accuracy: the contributor's (``PENALTY_FLAGGED_CHANGE``) for a wrong
change, the reviewer's (``PENALTY_FLAGGED_DECISION``) for a wrong decision. A wrong
rejection or revert also gives the contributor back the accuracy it cost them, and a
wrong change that was approved can be reverted with it, or later on
(``revert_flagged``).
"""

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from moderation import conf, notifications, review, scoring
from moderation.models import REVIEWED_STATUSES, ChangeSet, Flag, ReviewComment, ScoreEvent, Tier
from moderation.services import effective_tier, root_content_types

#: The constraint a flag on something already flagged breaks.
UNIQUE_FLAG = "one_open_or_upheld_flag_per_target"


class FlagError(Exception):
    """The flag was refused; the message says why, for the user."""


def can_flag(user):
    """Whether ``user`` may flag changes at all: T1 and up, when moderation is on."""
    if not conf.enabled() or not user.is_authenticated:
        return False
    return user.is_superuser or effective_tier(user) >= Tier.T1


def flaggable_targets(user, changeset, *, ignore_taken=False):
    """What of ``changeset`` ``user`` may flag as wrong now: a list of ``Flag.Target``.

    ``ignore_taken``: as if nothing on it were flagged, to tell why there is nothing.

    - The change, once approved, unless it is the user's own.
    - The review decision, once made, unless the user made it or is the contributor of
      an approved change (who has nothing to appeal). Not once an approved change has
      been reverted after a flag (``reverted_at``): its status no longer says what its
      reviewer decided, and the revert was a resolver's, not the reviewer's.

    Neither while a flag on it is open, or once one has been upheld, nor on a changeset
    whose model no longer exists, which no resolver would be shown.
    """
    if not can_flag(user) or changeset.content_type.model_class() is None:
        return []
    taken = (
        set()
        if ignore_taken
        else set(
            Flag.objects.filter(changeset=changeset)
            .exclude(upheld=False)
            .values_list("target", flat=True)
        )
    )
    targets = []
    is_contributor = user.pk == changeset.contributor_id
    if (
        changeset.status == ChangeSet.Status.APPROVED
        and not is_contributor
        and Flag.Target.CHANGE not in taken
    ):
        targets.append(Flag.Target.CHANGE)
    if (
        changeset.status in REVIEWED_STATUSES
        and changeset.reviewer_id is not None
        and changeset.reverted_at is None
        and user.pk != changeset.reviewer_id
        and not (is_contributor and changeset.status == ChangeSet.Status.APPROVED)
        and Flag.Target.DECISION not in taken
    ):
        targets.append(Flag.Target.DECISION)
    return targets


def refusal(user, changeset):
    """Why ``user`` can't flag ``changeset`` (``flaggable_targets`` is empty): what they
    could flag is flagged already, or there is nothing they could flag.
    """
    if flaggable_targets(user, changeset, ignore_taken=True):
        return _("This has already been flagged.")
    return _("You can't flag this.")


def _flagged_party(flag, changeset):
    """Whom ``flag`` reports on: the changeset's contributor (a change flag) or its
    reviewer (a decision flag).
    """
    return changeset.contributor if flag.target == Flag.Target.CHANGE else changeset.reviewer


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
            locked = (
                ChangeSet.objects.select_for_update(of=("self",))
                .select_related("content_type")
                .get(pk=changeset.pk)
            )
            if target not in flaggable_targets(reporter, locked):
                raise FlagError(_("You can't flag this."))
            flag = Flag.objects.create(
                changeset=locked, target=target, reporter=reporter, reason=reason
            )
            # Tell whoever it reports on: the contributor, or the reviewer.
            kind = (
                notifications.Kind.CHANGE_FLAGGED
                if target == Flag.Target.CHANGE
                else notifications.Kind.DECISION_FLAGGED
            )
            notifications.notify(
                _flagged_party(flag, locked), kind, changeset=locked, actor=reporter
            )
            return flag
    except IntegrityError as exc:
        if UNIQUE_FLAG not in str(exc):
            raise
        # Someone else flagged the same thing at the same moment.
        raise FlagError(_("This has already been flagged.")) from exc


def can_resolve(user, flag):
    """Whether ``user`` may resolve ``flag``: site admins and T3 contributors, unless
    they are party to it (its reporter, or the changeset's contributor or reviewer).

    A decision flag stays resolvable after its change is reverted following another
    flag (``reverted_at``), though no new one can be filed then: one filed before the
    revert can only have been about the approval, which is still the reviewer's.
    """
    if not conf.enabled() or not user.is_authenticated or not flag.is_open:
        return False
    changeset = flag.changeset
    if changeset.content_type.model_class() is None:
        # Its model is gone: nobody can see the change to judge it (resolvable_flags).
        return False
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


def can_revert_flagged(user, changeset):
    """Whether ``user`` may revert ``changeset`` now, after a flag on the change was
    upheld without reverting it: resolvers, except its contributor and reviewer.
    """
    if not can_resolve_any(user) or not review.can_revert_approved(changeset):
        return False
    if user.pk in {changeset.contributor_id, changeset.reviewer_id}:
        return False
    # Nor a reporter of the upheld flag: they couldn't resolve it, so they don't decide
    # what the resolver left undone either.
    upheld = changeset.flags.filter(target=Flag.Target.CHANGE, upheld=True)
    return upheld.exists() and not upheld.filter(reporter_id=user.pk).exists()


def revert_flagged(changeset, user):
    """Revert an approved change a flag was upheld on, which wasn't reverted then (the
    resolver left it, or the revert was refused at the time). Costs nothing more: the
    flag carried the penalty.

    Returns:
        Warnings from the revert about anything that couldn't be put back exactly.

    Raises:
        FlagError: ``user`` can't revert it, or the revert was refused.
    """
    try:
        with review.lock_conflicts_reported(), transaction.atomic():
            current = ChangeSet.objects.select_related("content_type").get(pk=changeset.pk)
            if not can_revert_flagged(user, current):
                raise FlagError(_("You can't revert this change."))
            warnings = review.revert_approved(current, user)
            # Stored, so in the site's language rather than the user's (see _comment).
            with translation.override(settings.LANGUAGE_CODE):
                body = _("The change has been reverted.")
            ReviewComment.objects.create(changeset=current, author=user, body=body)
    except review.ReviewError as exc:
        raise FlagError(str(exc)) from exc
    changeset.refresh_from_db()
    return warnings


def _apply_penalties(flag, changeset):
    if flag.target == Flag.Target.CHANGE:
        scoring.penalize(
            changeset.contributor,
            ScoreEvent.Reason.FLAGGED_CHANGE,
            conf.get("PENALTY_FLAGGED_CHANGE"),
            changeset,
        )
        return
    # Two profiles change: lock them in one order (see scoring.lock_profiles).
    scoring.lock_profiles(changeset.reviewer, changeset.contributor)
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
    # Stored, so in the site's language rather than the resolver's: everyone reads it.
    with translation.override(settings.LANGUAGE_CODE):
        target = flag.get_target_display().lower()
        if upheld:
            lines = [_("Flag upheld: %(target)s.") % {"target": target}]
            if reverted:
                lines.append(_("The change has been reverted."))
        else:
            lines = [_("Flag dismissed: %(target)s.") % {"target": target}]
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
            if not current.is_open:
                raise FlagError(_("This flag has already been resolved."))
            if not can_resolve(resolver, current):
                raise FlagError(_("You can't resolve this flag."))
            changeset = current.changeset
            # The changed objects (when reverting), then the changeset, then the flag,
            # on every path: the order a review locks them in, so two resolutions of
            # the same flag can't deadlock.
            if revert:
                try:
                    warnings = review.revert_approved(changeset, resolver)
                except review.ReviewError:
                    # Another resolver may have upheld it, reverting the change, while
                    # this one waited for the locks: say so, not why it can't revert.
                    if not Flag.objects.get(pk=flag.pk).is_open:
                        raise FlagError(_("This flag has already been resolved.")) from None
                    raise
            ChangeSet.objects.select_for_update(of=("self",)).filter(pk=changeset.pk).first()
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
            # Tell whoever it reported how it ended, as they were told it was filed.
            notifications.notify(
                _flagged_party(locked, changeset),
                notifications.Kind.FLAG_UPHELD if upheld else notifications.Kind.FLAG_DISMISSED,
                changeset=changeset,
                actor=resolver,
            )
    except review.ReviewError as exc:
        raise FlagError(str(exc)) from exc
    flag.refresh_from_db()
    return warnings

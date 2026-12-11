"""Who may do what in the review system: review, view, comment on, withdraw, flag and
resolve flags on changesets.

Each rule is a function of the user and what they act on. Those that depend on the user's
tier take it as ``tier`` (their ``effective_tier``, or a function returning it: see
``services.resolve_tier``) if the caller has it, and look it up otherwise. A page checks
many of them, so it uses a ``Permissions`` instead (``for_request``), which looks the
tier up once, when a rule first needs it, and shares it with the rest.
"""

from django.utils.functional import cached_property

from moderation import conf
from moderation.models import REVIEWED_STATUSES, ChangeSet, Flag, Tier
from moderation.services import edit_mode, effective_tier, is_high_impact, resolve_tier


def can_review_model(user, model, tier=None):
    """Whether ``user`` may review changes to ``model`` objects at all."""
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if is_high_impact(model):
        return resolve_tier(user, tier) >= Tier.T3
    return resolve_tier(user, tier) >= Tier.T2


def can_review(user, changeset, tier=None):
    """Whether ``user`` may approve, reject or revert ``changeset``.

    Nobody reviews their own changes, except superusers, who may always review their own.
    """
    if changeset.status != ChangeSet.Status.PENDING:
        return False
    if user.pk == changeset.contributor_id and not user.is_superuser:
        return False
    model = changeset.content_type.model_class()
    if model is None:
        # A stale content type: its model was removed or renamed.
        return False
    return can_review_model(user, model, tier)


def is_reviewer(user, tier=None):
    """Whether ``user`` may review changes to any model, i.e. sees the review queue."""
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return resolve_tier(user, tier) >= Tier.T2


def can_withdraw(user, changeset):
    """A held change waiting for review can be withdrawn by its contributor."""
    return (
        user.is_authenticated
        and user.pk == changeset.contributor_id
        and changeset.mode == ChangeSet.Mode.HELD
        and changeset.status == ChangeSet.Status.PENDING
    )


def can_comment(user, changeset, tier=None):
    """Reviewers of the changeset's model, and its contributor, can comment on it."""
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
    ``moderation.flags``), without commenting.
    """
    if can_comment(user, changeset, tier):
        return True
    if not user.is_authenticated:
        return False
    if changeset.reviewer_id is not None and user.pk == changeset.reviewer_id:
        return True
    if changeset.status not in REVIEWED_STATUSES:
        return False
    return resolve_tier(user, tier) >= Tier.T1


def can_revert_approved(changeset):
    """Whether ``changeset`` is an approved change that ``review.revert_approved`` can try
    to undo: live, or held and applied, so it has the history records it wrote.
    """
    return (
        changeset.status == ChangeSet.Status.APPROVED
        and bool(changeset.history_refs)
        and changeset.content_type.model_class() is not None
    )


def can_flag(user, tier=None):
    """Whether ``user`` may flag changes at all: T1 and up, when moderation is on."""
    if not conf.enabled() or not user.is_authenticated:
        return False
    return user.is_superuser or resolve_tier(user, tier) >= Tier.T1


def flaggable_targets(user, changeset, *, ignore_taken=False, tier=None):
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
    if not can_flag(user, tier) or changeset.content_type.model_class() is None:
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


def can_resolve_any(user, tier=None):
    """Whether ``user`` resolves flags, i.e. sees the flag queue."""
    if not conf.enabled() or not user.is_authenticated:
        return False
    return user.is_superuser or resolve_tier(user, tier) >= Tier.T3


def can_resolve(user, flag, tier=None):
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
    return can_resolve_any(user, tier)


def can_revert_flagged(user, changeset, tier=None):
    """Whether ``user`` may revert ``changeset`` now, after a flag on the change was
    upheld without reverting it: resolvers, except its contributor and reviewer.
    """
    if not can_resolve_any(user, tier) or not can_revert_approved(changeset):
        return False
    if user.pk in {changeset.contributor_id, changeset.reviewer_id}:
        return False
    # Nor a reporter of the upheld flag: they couldn't resolve it, so they don't decide
    # what the resolver left undone either.
    upheld = changeset.flags.filter(target=Flag.Target.CHANGE, upheld=True)
    return upheld.exists() and not upheld.filter(reporter_id=user.pk).exists()


class Permissions:
    """``user``'s permissions, for one request: the rules above, with the user's tier
    looked up once, when a rule first needs it, rather than by each rule.

    For what a page shows and whom it lets in, not for a decision itself: the review and
    flag actions (``moderation.review``, ``moderation.flags``) check again with a fresh
    tier once they hold the locks, and whether an edit is queued for review is decided
    afresh when it is saved (``moderation.live``).
    """

    def __init__(self, user):
        self.user = user

    @cached_property
    def tier(self):
        """``effective_tier``: a query for a contributor, none for anonymous users and
        superusers.
        """
        return effective_tier(self.user)

    #: Cached answers worked out from ``tier``: forgotten when it is set.
    _FROM_TIER = ("is_reviewer", "can_resolve_any")

    def set_tier(self, tier):
        """Use ``tier``, the user's ``effective_tier`` a caller has computed already (e.g.
        from the profile it loaded), rather than looking it up again.
        """
        self.__dict__["tier"] = tier
        for name in self._FROM_TIER:
            self.__dict__.pop(name, None)

    def _get_tier(self):
        # Passed to the rules as their ``tier``: they call it only if they need it.
        return self.tier

    def edit_mode(self, model):
        return edit_mode(self.user, model, self._get_tier)

    def can_review_model(self, model):
        return can_review_model(self.user, model, self._get_tier)

    def can_review(self, changeset):
        return can_review(self.user, changeset, self._get_tier)

    @cached_property
    def is_reviewer(self):
        return is_reviewer(self.user, self._get_tier)

    def can_withdraw(self, changeset):
        return can_withdraw(self.user, changeset)

    def can_comment(self, changeset):
        return can_comment(self.user, changeset, self._get_tier)

    def can_view(self, changeset):
        return can_view(self.user, changeset, self._get_tier)

    def flaggable_targets(self, changeset, *, ignore_taken=False):
        return flaggable_targets(
            self.user, changeset, ignore_taken=ignore_taken, tier=self._get_tier
        )

    @cached_property
    def can_resolve_any(self):
        return can_resolve_any(self.user, self._get_tier)

    def can_resolve(self, flag):
        return can_resolve(self.user, flag, self._get_tier)

    def can_revert_flagged(self, changeset):
        return can_revert_flagged(self.user, changeset, self._get_tier)


def for_request(request):
    """The ``Permissions`` of ``request``'s user, made once per request and shared by
    the views, template tags and context processors that render it.

    Made again if the request's user changes (a login or logout during the request).
    """
    permissions = getattr(request, "_moderation_permissions", None)
    if permissions is None or permissions.user is not request.user:
        permissions = request._moderation_permissions = Permissions(request.user)
    return permissions

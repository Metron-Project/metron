from django.utils.functional import cached_property

from moderation import conf
from moderation.notifications import NotificationsLink
from moderation.services import effective_tier, is_reviewer, reviewable_changesets


class ReviewQueueLink:
    """The navbar's review queue link. Lazy: the queries run only if a template asks."""

    def __init__(self, user):
        self.user = user

    @cached_property
    def tier(self):
        return effective_tier(self.user)

    @cached_property
    def shown(self):
        """Whether to show the link: to reviewers, when moderation is on."""
        if not conf.enabled() or not self.user.is_authenticated:
            return False
        return self.user.is_superuser or is_reviewer(self.user, self.tier)

    @cached_property
    def count(self):
        """How many changes are waiting for this reviewer."""
        if not self.shown:
            return 0
        tier = None if self.user.is_superuser else self.tier
        return reviewable_changesets(self.user, tier).count()


def notifications(request):
    """Add ``review_notifications``, a ``NotificationsLink`` for the current user."""
    user = getattr(request, "user", None)
    return {"review_notifications": NotificationsLink(user)} if user is not None else {}


def review_queue(request):
    """Add ``review_queue``, a ``ReviewQueueLink`` for the current user."""
    user = getattr(request, "user", None)
    return {"review_queue": ReviewQueueLink(user)} if user is not None else {}

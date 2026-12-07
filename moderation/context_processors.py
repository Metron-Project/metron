from django.utils.functional import cached_property

from moderation import conf
from moderation.services import is_reviewer, reviewable_changesets


class ReviewQueueLink:
    """The navbar's review queue link. Lazy: the queries run only if a template asks."""

    def __init__(self, user):
        self.user = user

    @cached_property
    def shown(self):
        """Whether to show the link: to reviewers, when moderation is on."""
        return conf.enabled() and is_reviewer(self.user)

    @cached_property
    def count(self):
        """How many changes are waiting for this reviewer."""
        return reviewable_changesets(self.user).count() if self.shown else 0


def review_queue(request):
    """Add ``review_queue``, a ``ReviewQueueLink`` for the current user."""
    user = getattr(request, "user", None)
    return {"review_queue": ReviewQueueLink(user)} if user is not None else {}

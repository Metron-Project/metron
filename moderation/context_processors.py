from django.utils.functional import cached_property

from moderation import conf, permissions
from moderation.notifications import NotificationsLink
from moderation.services import reviewable_changesets


class ReviewQueueLink:
    """The navbar's review queue link. Lazy: the queries run only if a template asks.

    ``user_permissions`` is the request's ``Permissions``, so the page's own checks
    share its tier lookup.
    """

    def __init__(self, user_permissions):
        self.permissions = user_permissions
        self.user = user_permissions.user

    @cached_property
    def shown(self):
        """Whether to show the link: to reviewers, when moderation is on."""
        if not conf.enabled() or not self.user.is_authenticated:
            return False
        return self.permissions.is_reviewer

    @cached_property
    def count(self):
        """How many changes are waiting for this reviewer."""
        if not self.shown:
            return 0
        tier = None if self.user.is_superuser else self.permissions.tier
        return reviewable_changesets(self.user, tier).count()


def notifications(request):
    """Add ``review_notifications``, a ``NotificationsLink`` for the current user."""
    user = getattr(request, "user", None)
    return {"review_notifications": NotificationsLink(user)} if user is not None else {}


def review_queue(request):
    """Add ``review_queue``, a ``ReviewQueueLink`` for the current user."""
    user = getattr(request, "user", None)
    if user is None:
        return {}
    return {"review_queue": ReviewQueueLink(permissions.for_request(request))}

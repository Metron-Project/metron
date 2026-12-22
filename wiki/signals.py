"""Signals the wiki sends, for its plugins to act on."""

from django.dispatch import Signal

#: An article was switched to another of its revisions (e.g. back to an older one from its
#: history), which saves no new revision. Sent with ``request``, ``article``,
#: ``revision`` (now current) and ``previous`` (current before).
article_revision_changed = Signal()

#: An attachment was switched to another of its revisions, as for an article. Sent with
#: ``request``, ``attachment``, ``revision`` and ``previous``.
attachment_revision_changed = Signal()

#: Someone opened an article's page: for a deleted article, the page saying so. Sent with
#: ``request`` and ``article``, also for a browser's prefetch or prerender, which
#: receivers check for themselves if it matters.
article_viewed = Signal()

"""Signals the wiki sends, for its plugins to act on."""

from django.dispatch import Signal

#: Someone opened an article's page: for a deleted article, the page saying so. Sent with
#: ``request`` and ``article``, also for a browser's prefetch or prerender, which
#: receivers check for themselves if it matters.
article_viewed = Signal()

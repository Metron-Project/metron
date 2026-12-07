"""Switch off live-change tracking for writes the review system makes itself."""

from contextlib import contextmanager
from contextvars import ContextVar

_suppressed = ContextVar("moderation_changesets_suppressed", default=False)


@contextmanager
def suppress_changesets():
    """Don't add the history records written inside this block to any changeset.

    For writes made by the review system: replaying an approved held change on its
    contributor's behalf, and a reviewer's revert.
    """
    token = _suppressed.set(True)
    try:
        yield
    finally:
        _suppressed.reset(token)


def changesets_suppressed():
    """Whether the current code runs inside ``suppress_changesets()``."""
    return _suppressed.get()

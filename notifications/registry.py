"""The kinds of notification, registered by the apps that send them.

Each kind words its notifications (``message``), says where they lead (``url``), which
of them can be shown (``visibility``) and how to load what they are about
(``target_queryset``). The ``notifications`` app knows nothing of any source: each one
registers its kinds, from its ``AppConfig.ready()``.
"""

from django.db.models import Q
from django.utils.translation import gettext as _


class NotificationKind:
    """One kind of notification, e.g. ``review.approved``.

    Subclass it and override ``message``; the other hooks have defaults. Hooks are given
    the ``Notification``, whose ``target`` is what it is about.
    """

    def __init__(self, key, label):
        """``key``, as stored in ``Notification.kind``, namespaced by its source (e.g.
        ``review.approved``); ``label``, a short name for it, e.g. for the admin.
        """
        self.key = key
        self.label = label

    def message(self, notification):
        """``notification``'s text, in the active language."""
        raise NotImplementedError

    def url(self, notification):
        """Where ``notification`` leads, or ``""`` for nowhere."""
        return ""

    def visibility(self, user):
        """A filter on ``user``'s notifications of this kind, keeping those that can be
        shown: e.g. not those about something they may no longer see.
        """
        return Q()

    def target_queryset(self):
        """The queryset to load this kind's targets with (they are loaded together, one
        queryset per model), or ``None`` if it has none, or needs nothing special.
        """
        return

    def __repr__(self):
        return f"<{type(self).__name__} {self.key}>"


class UnknownKind(NotificationKind):
    """Stands in for a kind nobody registered, e.g. one whose source was removed, so a
    stray row can't break a page.
    """

    def message(self, notification):
        return _("You have a notification.")


_kinds: dict[str, NotificationKind] = {}


def register(*kinds):
    """Register ``kinds``, ``NotificationKind`` instances.

    Raises:
        ValueError: A different kind is already registered under one's key.
    """
    for kind in kinds:
        registered = _kinds.get(kind.key)
        if registered is not None and registered is not kind:
            raise ValueError(f"A notification kind is already registered as {kind.key!r}.")
        _kinds[kind.key] = kind


def unregister(key):
    """Forget the kind registered as ``key``, if one is (for tests)."""
    _kinds.pop(key, None)


def get(key):
    """The kind registered as ``key``, or an ``UnknownKind`` for it."""
    kind = _kinds.get(key)
    return kind if kind is not None else UnknownKind(key, key)


def is_registered(key):
    return key in _kinds


def kinds():
    """All the registered kinds."""
    return list(_kinds.values())

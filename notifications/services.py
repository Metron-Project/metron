"""Sending, listing and reading notifications, whatever their source.

Sources send with ``notify``, giving a registered kind (``notifications.registry``);
pages show ``visible`` ones, worded by ``message`` and linked by ``url``.
"""

from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.prefetch import GenericPrefetch
from django.db.models import Q
from django.utils import timezone
from django.utils.functional import cached_property

from notifications import registry
from notifications.models import Notification


def notify(recipient, kind, *, target=None, actor=None, data=None):
    """Tell ``recipient`` that ``kind`` happened, to ``target`` if it is about something.

    Nobody is told about their own doing (``actor`` is ``recipient``). Written in the
    caller's transaction, so it is rolled back with the action it reports.

    Returns:
        The ``Notification``, or ``None`` if none was sent.

    Raises:
        ValueError: ``kind`` isn't registered.
    """
    if not registry.is_registered(kind):
        raise ValueError(f"Unknown notification kind: {kind!r}.")
    if recipient is None:
        return None
    if actor is not None and actor.pk == recipient.pk:
        return None
    return Notification.objects.create(
        recipient=recipient, kind=kind, target=target, actor=actor, data=data or {}
    )


def _visibility(user):
    """A filter keeping the notifications of registered kinds that each kind would show
    ``user``. Kinds with the same filter share one condition.
    """
    groups = []
    for kind in registry.kinds():
        condition = kind.visibility(user)
        for group in groups:
            if group[0] == condition:
                group[1].append(kind.key)
                break
        else:
            groups.append((condition, [kind.key]))
    if not groups:
        return None
    visibility = Q()
    for condition, keys in groups:
        visibility |= Q(kind__in=keys) & condition
    return visibility


def visible(user):
    """``user``'s notifications that can be shown: those of registered kinds, less any
    their kind hides (``NotificationKind.visibility``).
    """
    visibility = _visibility(user)
    if visibility is None:
        return Notification.objects.none()
    return Notification.objects.filter(recipient=user).filter(visibility)


def unread(user):
    """``user``'s unread notifications, of those that can be shown (``visible``)."""
    return visible(user).filter(read_at__isnull=True)


def for_display(queryset):
    """``queryset`` with what wording and linking its notifications needs loaded: their
    actors, and their targets, each model's with its kind's ``target_queryset``.
    """
    querysets = {}
    for kind in registry.kinds():
        target_queryset = kind.target_queryset()
        if target_queryset is not None:
            querysets.setdefault(target_queryset.model, target_queryset)
    queryset = queryset.select_related("actor")
    if querysets:
        return queryset.prefetch_related(GenericPrefetch("target", list(querysets.values())))
    return queryset.prefetch_related("target")


def message(notification):
    """``notification``'s text, in the active language."""
    return registry.get(notification.kind).message(notification)


def url(notification):
    """Where ``notification`` leads, or ``""`` for nowhere."""
    return registry.get(notification.kind).url(notification)


def mark_read(user, *, target=None, kinds=None, **filters):
    """Mark ``user``'s unread notifications read: those about ``target``, of ``kinds``
    and matching ``filters`` (e.g. ``pk=``), or all of them.

    Returns:
        How many were marked.
    """
    queryset = Notification.objects.filter(recipient=user, read_at__isnull=True, **filters)
    if target is not None:
        queryset = queryset.filter(
            content_type=ContentType.objects.get_for_model(target), object_id=target.pk
        )
    if kinds is not None:
        queryset = queryset.filter(kind__in=kinds)
    return queryset.update(read_at=timezone.now())


#: Request headers a browser sends with a speculative fetch (a prefetch or prerender),
#: which nobody has looked at yet.
PREFETCH_HEADERS = ("Sec-Purpose", "Purpose", "X-Purpose", "X-Moz")


def is_prefetch(request):
    """Whether ``request`` is a browser's prefetch or prerender, not a visit."""
    return any(
        "prefetch" in request.headers.get(header, "").lower()
        or "preview" in request.headers.get(header, "").lower()
        for header in PREFETCH_HEADERS
    )


def mark_read_on(request, *, target=None, kinds=None):
    """Mark the notifications the request's user has now seen read: those about
    ``target`` and of ``kinds`` (see ``mark_read``), when they open or act on the page
    showing it.

    Not on a browser's prefetch or prerender of that page (``is_prefetch``), which
    nobody has seen yet.

    Returns:
        How many were marked.
    """
    user = request.user
    if not user.is_authenticated or is_prefetch(request):
        return 0
    return mark_read(user, target=target, kinds=kinds)


class NotificationsLink:
    """The navbar's notifications link. Lazy: the query runs only if a template asks."""

    def __init__(self, user):
        self.user = user

    @cached_property
    def shown(self):
        """Shown to logged-in users."""
        return self.user.is_authenticated

    @cached_property
    def count(self):
        """How many unread notifications the user has."""
        return unread(self.user).count() if self.shown else 0

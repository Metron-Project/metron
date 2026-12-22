from notifications.services import NotificationsLink


def notifications(request):
    """Add ``notifications_link``, a ``NotificationsLink`` for the current user."""
    user = getattr(request, "user", None)
    return {"notifications_link": NotificationsLink(user)} if user is not None else {}

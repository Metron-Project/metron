from django import template

from wiki.plugins.watch import services

register = template.Library()


@register.inclusion_tag("wiki/plugins/watch/watch_button.html", takes_context=True)
def watch_button(context, article):
    """A Watch/Unwatch button for ``article``, for a logged-in user who may read it."""
    request = context.get("request")
    user = getattr(request, "user", None)
    shown = bool(user and user.is_authenticated and article.can_read(user))
    return {
        "shown": shown,
        "article": article,
        "watching": shown and services.is_watching(user, article),
        "next": request.get_full_path() if request is not None else "",
        "csrf_token": context.get("csrf_token"),
    }

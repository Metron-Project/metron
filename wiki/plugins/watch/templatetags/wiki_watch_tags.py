from django import template

from wiki.plugins.watch import services

register = template.Library()


@register.inclusion_tag("wiki/plugins/watch/watch_button.html", takes_context=True)
def watch_button(context, article):
    """A Watch/Unwatch button for ``article``, for a logged-in user who may read it."""
    request = context.get("request")
    next_url = request.get_full_path() if request is not None else ""
    return {
        **services.button_context(request, article, next_url),
        "csrf_token": context.get("csrf_token"),
    }

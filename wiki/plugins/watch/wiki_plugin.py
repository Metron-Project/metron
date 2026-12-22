from wiki.core.plugins import registry
from wiki.core.plugins.base import BasePlugin
from wiki.plugins.watch import views


class WatchPlugin(BasePlugin):
    """Watching articles: told when someone else changes them (``notifications``).

    Its view is the article's plugin page (``wiki:plugin`` with ``slug="watch"``),
    which the Watch/Unwatch button posts to; it has no tab.
    """

    slug = "watch"
    # Static: a function stored on the class would otherwise be bound to the plugin.
    article_view = staticmethod(views.WatchView.as_view())


registry.register(WatchPlugin)

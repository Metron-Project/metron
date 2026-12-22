from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class WatchConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "wiki.plugins.watch"
    label = "wiki_watch"
    verbose_name = _("Wiki watching")

    def ready(self):
        # Deferred: these import models, which can't be loaded until the app registry is
        # ready.
        from wiki.plugins.watch import handlers, notifications  # noqa: PLC0415

        notifications.register_kinds()
        handlers.connect()

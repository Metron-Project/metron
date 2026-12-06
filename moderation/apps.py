from django.apps import AppConfig


class ModerationConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "moderation"
    verbose_name = "Moderation"

    def ready(self):
        # Registers the system checks. Deferred: they import models, which can't be
        # loaded until the app registry is ready.
        from moderation import checks  # noqa: F401, PLC0415

from django.apps import AppConfig
from django.db.models.signals import post_delete, pre_delete
from simple_history.signals import post_create_historical_record


class ModerationConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "moderation"
    verbose_name = "Moderation"

    def ready(self):
        # Deferred: these import models, which can't be loaded until the app registry is
        # ready. Importing checks registers the system checks.
        from moderation import checks, live  # noqa: F401, PLC0415

        post_create_historical_record.connect(
            live.record_live_change, dispatch_uid="moderation_record_live_change"
        )
        pre_delete.connect(live.root_pre_delete, dispatch_uid="moderation_root_pre_delete")
        post_delete.connect(live.root_post_delete, dispatch_uid="moderation_root_post_delete")

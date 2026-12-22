from django.apps import AppConfig
from django.db.models.signals import post_delete, pre_delete
from simple_history.signals import post_create_historical_record

from comicsdb.files import KEEP_REPLACED_FILES


class ModerationConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "moderation"
    verbose_name = "Moderation"

    def ready(self):
        # Deferred: these import models, which can't be loaded until the app registry is
        # ready. Importing checks registers the system checks.
        from moderation import checks, held, live, notifications  # noqa: F401, PLC0415

        notifications.register_kinds()

        if live.is_reviewed_edit not in KEEP_REPLACED_FILES:
            KEEP_REPLACED_FILES.append(live.is_reviewed_edit)
        post_create_historical_record.connect(
            live.record_live_change, dispatch_uid="moderation_record_live_change"
        )
        post_create_historical_record.connect(
            held.collect_record, dispatch_uid="moderation_collect_held_record"
        )
        post_delete.connect(
            held.changeset_post_delete,
            sender=self.get_model("ChangeSet"),
            dispatch_uid="moderation_changeset_post_delete",
        )
        # Only for the reviewed models: a receiver for every model would stop Django
        # deleting any model's rows in bulk (Collector.can_fast_delete).
        for label in live.ROOT_MODELS:
            model = self.apps.get_model(label)
            pre_delete.connect(
                live.root_pre_delete, sender=model, dispatch_uid=f"moderation_pre_delete_{label}"
            )
            post_delete.connect(
                live.root_post_delete,
                sender=model,
                dispatch_uid=f"moderation_post_delete_{label}",
            )

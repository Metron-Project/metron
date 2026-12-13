from django.apps import AppConfig, apps
from django.contrib.auth import get_user_model
from django.db.models.signals import m2m_changed, post_delete, post_save

from reading_lists.signals import (
    invalidate_reading_list_editor_cache,
    update_reading_list_modified_on_item_change,
)


class ReadingListsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "reading_lists"

    def ready(self):
        reading_list_item = self.get_model("ReadingListItem")
        post_save.connect(
            update_reading_list_modified_on_item_change,
            sender=reading_list_item,
            dispatch_uid="post_save_reading_list_item_modified",
        )
        post_delete.connect(
            update_reading_list_modified_on_item_change,
            sender=reading_list_item,
            dispatch_uid="post_delete_reading_list_item_modified",
        )
        group = apps.get_model("auth", "Group")
        m2m_changed.connect(
            invalidate_reading_list_editor_cache,
            sender=get_user_model().groups.through,
            dispatch_uid="invalidate_reading_list_editor_cache_membership",
        )
        post_save.connect(
            invalidate_reading_list_editor_cache,
            sender=group,
            dispatch_uid="invalidate_reading_list_editor_cache_group_save",
        )
        post_delete.connect(
            invalidate_reading_list_editor_cache,
            sender=group,
            dispatch_uid="invalidate_reading_list_editor_cache_group_delete",
        )

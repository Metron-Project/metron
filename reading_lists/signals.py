from contextlib import suppress

from django.utils import timezone

# Attribute caching a user's 'reading list editor' group membership (see
# reading_lists.models.is_reading_list_editor).
EDITOR_GROUP_CACHE_ATTR = "_in_reading_list_editor_group"


def clear_reading_list_editor_cache(sender, instance, action, **kwargs):
    """Forget a user's cached editor group membership when their groups change.

    Only the user object whose groups were changed (``user.groups.add(...)``) is
    reached; like Django's own permission cache, other copies of the user keep
    their cached value until reloaded.
    """
    if action in {"post_add", "post_remove", "post_clear"}:
        with suppress(AttributeError):
            delattr(instance, EDITOR_GROUP_CACHE_ATTR)


def update_reading_list_modified_on_item_change(sender, instance, **kwargs):
    from reading_lists.models import ReadingList  # noqa: PLC0415

    ReadingList.objects.filter(pk=instance.reading_list_id).update(modified=timezone.now())

from contextlib import contextmanager
from contextvars import ContextVar

from django.utils import timezone

# Attribute caching a user's 'reading list editor' group membership, as a
# (generation, in_group) pair (see reading_lists.models.is_reading_list_editor).
EDITOR_GROUP_CACHE_ATTR = "_in_reading_list_editor_group"

_editor_cache_generation = 0


def editor_cache_generation() -> int:
    """The current generation; cached memberships from an older one are stale."""
    return _editor_cache_generation


def invalidate_reading_list_editor_cache(**kwargs):
    """Make every cached editor group membership in this process stale.

    Connected to changes of any user's groups, from either side (``user.groups``
    or ``group.user_set``), and to groups being saved (e.g. renamed) or deleted.
    A counter rather than clearing the cache on one object, so other copies of
    the same user, such as the admin form's, are covered too.
    """
    global _editor_cache_generation  # noqa: PLW0603
    action = kwargs.get("action")
    if action is None or action in {"post_add", "post_remove", "post_clear"}:
        _editor_cache_generation += 1


# Ids of the reading lists whose items are being changed in bulk right now. Their
# per-item signal is skipped; the bulk change bumps ``modified`` once itself.
_bulk_changing_lists: ContextVar[frozenset[int]] = ContextVar(
    "bulk_changing_reading_lists", default=frozenset()
)


@contextmanager
def bulk_item_change(reading_list_id):
    """Skip the per-item ``modified`` bump for this list inside the block.

    For bulk changes (such as deleting many items with one queryset delete,
    which still sends post_delete for every row) that bump ``modified`` once
    themselves instead of once per item.
    """
    token = _bulk_changing_lists.set(_bulk_changing_lists.get() | {reading_list_id})
    try:
        yield
    finally:
        _bulk_changing_lists.reset(token)


def update_reading_list_modified_on_item_change(sender, instance, **kwargs):
    from reading_lists.models import ReadingList  # noqa: PLC0415

    if instance.reading_list_id in _bulk_changing_lists.get():
        return
    ReadingList.objects.filter(pk=instance.reading_list_id).update(modified=timezone.now())

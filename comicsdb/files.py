"""Deleting the image files that edits replace or delete.

Kept free of model imports, so ``comicsdb.signals`` can use it before models load.
"""

from pathlib import Path

from django.db import transaction
from django.utils.crypto import get_random_string
from sorl.thumbnail import delete as delete_image

#: Callables ``(instance, origin=None) -> bool``. When any returns True, a file an edit
#: of ``instance`` replaces or deletes is kept: the review system registers one, so an
#: edit still waiting for review can be reverted with its files.
KEEP_REPLACED_FILES = []


def keep_replaced_files(instance, origin=None):
    """Whether files an edit of ``instance`` replaces or deletes must be kept for now.

    ``origin``, for a deletion, is what ``delete()`` was called on (``pre_delete``'s
    ``origin``): ``instance`` itself, a queryset, or an object the delete cascaded from.
    """
    return any(keep(instance, origin=origin) for keep in KEEP_REPLACED_FILES)


def delete_unless_in_use(model, file):
    """Delete ``file`` and its thumbnails, unless an object of ``model`` still uses it.

    One object's file can be another's too, e.g. when an upload was stored over a file of
    the same name. Call it once the change that stopped using the file is committed.
    """
    if model._base_manager.filter(**{file.field.attname: file.name}).exists():
        return
    # Removes its thumbnails as well.
    delete_image(file)


def delete_file_on_commit(old_file, instance):
    """Delete ``old_file``, which ``instance``'s save replaces, once the transaction
    commits.

    Deleted at once, a file outlives nothing: if the transaction then rolls back, the
    restored row points at a file that is gone. Outside a transaction it is deleted now,
    so call it after the save has written the row: the old row would still use the file.
    Not deleted if ``keep_replaced_files(instance)``, if the new upload was stored under
    the same name, over the old file (media storage overwrites), or if another object of
    the model still uses the file, e.g. one whose upload was stored over it.
    """
    if keep_replaced_files(instance):
        return
    field = old_file.field

    def delete():
        if getattr(instance, field.attname).name == old_file.name:
            return
        delete_unless_in_use(type(instance), old_file)

    # robust: the change is already saved, so a storage error is logged, not raised, and
    # doesn't stop the other deletions.
    transaction.on_commit(delete, robust=True)


def avoid_overwrite(instance, field_name="image"):
    """Give a new upload to ``instance`` a unique name if its path is taken.

    Media storage overwrites a file uploaded under a name in use, e.g. a second
    ``cover.jpg`` the same day. That would replace another object's file, or one kept so
    a pending change can be reverted. Whoever uploads, the file there may be needed, so
    the new upload is always renamed. Call it in ``save()``, before the file is stored.
    """
    file = getattr(instance, field_name)
    if not file or file._committed:
        return
    field = file.field
    if field.storage.exists(field.generate_filename(instance, file.name)):
        path = Path(file.name)
        file.name = f"{path.stem}_{get_random_string(7).lower()}{path.suffix}"

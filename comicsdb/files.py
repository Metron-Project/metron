"""Deleting the image files that edits replace or delete.

Kept free of model imports, so ``comicsdb.signals`` can use it before models load.
"""

from django.db import transaction

#: Callables ``(instance) -> bool``. When any returns True, a file an edit of
#: ``instance`` replaces or deletes is kept: the review system registers one, so an edit
#: still waiting for review can be reverted with its files.
KEEP_REPLACED_FILES = []


def keep_replaced_files(instance):
    """Whether files an edit of ``instance`` replaces or deletes must be kept for now."""
    return any(keep(instance) for keep in KEEP_REPLACED_FILES)


def delete_file_on_commit(old_file, instance):
    """Delete ``old_file``, which ``instance``'s save replaces, once the transaction
    commits.

    Deleted at once, a file outlives nothing: if the transaction then rolls back, the
    restored row points at a file that is gone. Outside a transaction it is deleted now.
    Not deleted if ``keep_replaced_files(instance)``, or if the new upload was stored
    under the same name, over the old file (media storage overwrites).
    """
    if keep_replaced_files(instance):
        return
    field_name = old_file.field.name

    def delete():
        if getattr(instance, field_name).name == old_file.name:
            return
        old_file.delete(save=False)

    transaction.on_commit(delete)

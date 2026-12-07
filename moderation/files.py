"""Image files kept while a live changeset waits for review.

An edit reviewed after going live doesn't delete the files it replaces or deletes
(``live.is_reviewed_edit``), so a revert can put them back. Once the changeset is
decided, ``cleanup`` deletes the files its objects referenced but no longer use.
"""

from functools import partial

from django.db import transaction
from django.db.models import FileField
from sorl.thumbnail import delete as delete_image


def _delete(field, name):
    file = field.attr_class(None, field, name)
    if file.storage.exists(name):
        # Removes its thumbnails as well.
        delete_image(file)


def cleanup(objects):
    """After a decision, delete (on commit) the files each object's base or changeset
    records referenced that the object no longer uses.

    Args:
        objects: The changeset's ``moderation.diff.ObjectChanges``.
    """
    for changes in objects:
        file_fields = [f for f in changes.model._meta.concrete_fields if isinstance(f, FileField)]
        if not file_fields:
            continue
        current = changes.model._base_manager.filter(pk=changes.pk).first()
        for field in file_fields:
            in_use = getattr(current, field.attname).name if current is not None else None
            referenced = {
                getattr(record, field.attname)
                for record in (changes.base, *changes.records)
                if record is not None
            }
            for name in referenced - {in_use, None, ""}:
                transaction.on_commit(partial(_delete, field, name))

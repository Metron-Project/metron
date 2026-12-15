"""Image files kept while a live changeset waits for review.

An edit reviewed after going live doesn't delete the files it replaces or deletes
(``live.is_reviewed_edit``), so a revert can put them back. Once the changeset is
decided, ``cleanup`` deletes the files that decision leaves unused: those the changeset
replaced or deleted, if it was approved, or those it uploaded, if it was reverted. Only
this changeset's own files: another pending changeset on the same object may still need
the rest for its own revert.
"""

from collections import defaultdict
from functools import partial

from django.db import transaction
from django.db.models import FileField
from sorl.thumbnail import delete as delete_image


def _delete(field, name):
    """Delete the file ``name`` of ``field``, and its thumbnails.

    Not checked with ``exists()`` first: deleting a file that isn't there is no error
    (in local and S3 storage alike), and its thumbnails are still cleaned up.
    """
    delete_image(field.attr_class(None, field, name))


def _own_files(changes, field, *, approved):
    """The file names in ``field`` that the changeset's own records replaced or deleted
    (``approved``), or uploaded (not ``approved``).
    """
    names = set()
    for previous, record in changes.with_previous():
        if not changes.is_own(record):
            continue
        old = getattr(previous, field.attname) if previous is not None else None
        new = getattr(record, field.attname)
        if record.history_type == "-":
            if approved:
                names.add(new)
        elif previous is None or previous.history_type == "-" or old != new:
            names.add(old if approved else new)
    return names - {None, ""}


def cleanup(objects, *, approved):
    """After a decision, delete (on commit) the files it leaves unused.

    A file still used by any object of the model is kept: one object's file can be
    another's too, e.g. when an upload was stored over a file of the same name.

    Args:
        objects: The changeset's ``moderation.diff.ObjectChanges``.
        approved: Whether the changeset was approved, rather than reverted.
    """
    candidates = defaultdict(set)  # (model, field) -> file names
    for changes in objects:
        fields = [f for f in changes.model._meta.concrete_fields if isinstance(f, FileField)]
        for field in fields:
            candidates[changes.model, field] |= _own_files(changes, field, approved=approved)
    for (model, field), names in candidates.items():
        if not names:
            continue
        # One query per model and field.
        in_use = set(
            model._base_manager.filter(**{f"{field.attname}__in": names}).values_list(
                field.attname, flat=True
            )
        )
        for name in names - in_use:
            # robust: the decision is already saved, so a storage error is logged, not
            # raised, and doesn't stop the other deletions.
            transaction.on_commit(partial(_delete, field, name), robust=True)

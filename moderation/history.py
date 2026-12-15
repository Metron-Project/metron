"""The review side of an object's history page (#713): each edit's review status and
notes, and the held changes to the object that were never applied.

Decided changes' review notes are public on the object's history, to everyone who can
see the history. A change still waiting for review is shown in full only to those who
may open it (``permissions.can_view``): to others, an edit's status alone.
"""

from functools import reduce
from operator import or_

from django.contrib.contenttypes.models import ContentType
from django.db.models import Prefetch, Q

from moderation import conf, live
from moderation.models import REVIEWED_STATUSES, ChangeSet, ReviewComment

#: How many of the newest held changes never applied the page lists.
UNAPPLIED_SHOWN = 10


def _with_comments(queryset):
    return queryset.select_related("contributor", "reviewer", "content_type").prefetch_related(
        Prefetch("comments", ReviewComment.objects.select_related("author", "guideline"))
    )


def _records(record):
    """The history records one entry of the page stands for (see ``merge_records``)."""
    return getattr(record, "merged_records", None) or [record]


def attach_reviews(obj, history_list, user_permissions):
    """Set ``record.reviews`` on each history record of the page: the changesets that
    cover any of the records it stands for, newest first. Return the rest of the context
    the history template needs.

    ``user_permissions`` is the viewer's ``moderation.permissions.Permissions``. Each
    changeset has ``viewable`` (whether they may open it) and ``notes_shown`` (whether
    its notes may be shown to them). Its notes are shown once, on its newest
    entry on the page (``record.review_notes``).

    Returns:
        ``review_enabled``; ``unapplied_changes``, the newest ``UNAPPLIED_SHOWN`` of the
        object's held changes that are waiting or were rejected, which have no history
        records of their own (waiting ones only for those who may open them); and
        ``unapplied_hidden``, how many more there are. Empty while the review system is
        off.
    """
    if not conf.enabled():
        return {}
    user = user_permissions.user
    content_type = ContentType.objects.get_for_model(obj)
    changesets = ChangeSet.objects.filter(content_type=content_type, object_id=obj.pk)
    refs = {
        tuple(live.history_ref(member)) for record in history_list for member in _records(record)
    }
    by_ref = {}
    if refs:
        # Only those covering a record on this page: an object can have many changesets.
        covering = reduce(or_, (Q(history_refs__contains=[list(ref)]) for ref in refs))
        for changeset in _with_comments(changesets.filter(covering)):
            for ref in changeset.history_refs:
                by_ref[tuple(ref)] = changeset

    unapplied = changesets.filter(
        mode=ChangeSet.Mode.HELD,
        status__in=(ChangeSet.Status.PENDING, ChangeSet.Status.REJECTED),
    )
    if not user_permissions.can_review_model(type(obj)):
        # A waiting change only to those who may open it (permissions.can_view): its
        # contributor, and its model's reviewers.
        unapplied = unapplied.filter(Q(status=ChangeSet.Status.REJECTED) | Q(contributor=user))
    unapplied_count = unapplied.count()
    unapplied = list(_with_comments(unapplied).order_by("-created_on", "-pk")[:UNAPPLIED_SHOWN])

    for changeset in {c.pk: c for c in [*by_ref.values(), *unapplied]}.values():
        changeset.viewable = user_permissions.can_view(changeset)
        changeset.notes_shown = changeset.viewable or changeset.status in REVIEWED_STATUSES
    shown = set()
    for record in history_list:  # Newest first.
        found = {}
        for member in reversed(_records(record)):
            changeset = by_ref.get(tuple(live.history_ref(member)))
            if changeset is not None:
                found.setdefault(changeset.pk, changeset)
        record.reviews = list(found.values())
        record.review_notes = [
            changeset
            for changeset in record.reviews
            if changeset.pk not in shown and changeset.notes_shown
        ]
        shown.update(changeset.pk for changeset in record.reviews)
    return {
        "review_enabled": True,
        "unapplied_changes": unapplied,
        "unapplied_hidden": unapplied_count - len(unapplied),
    }

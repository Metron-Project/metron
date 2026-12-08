"""The review side of an object's history page (#713): each edit's review status and
comments, and the held changes to the object that were never applied.

Review feedback is public on the object's history, to everyone who can see the history.
"""

from functools import reduce
from operator import or_

from django.contrib.contenttypes.models import ContentType
from django.db.models import Prefetch, Q

from moderation import conf, live, review
from moderation.models import ChangeSet, ReviewComment


def _with_comments(queryset):
    return queryset.select_related("contributor", "reviewer", "content_type").prefetch_related(
        Prefetch("comments", ReviewComment.objects.select_related("author", "guideline"))
    )


def attach_reviews(obj, history_list, user):
    """Set ``record.review`` on each history record of the page that a changeset covers,
    and return the context the history template needs.

    A changeset's comments are shown once, on its newest record on the page
    (``record.show_review_comments``). ``review.viewable`` says whether ``user`` may
    open the changeset itself.

    Returns:
        ``review_enabled``, and ``unapplied_changes``: the object's held changes that are
        waiting or were rejected, newest first, which have no history records of their
        own. Empty while the review system is off.
    """
    if not conf.enabled():
        return {}
    content_type = ContentType.objects.get_for_model(obj)
    changesets = ChangeSet.objects.filter(content_type=content_type, object_id=obj.pk)
    refs = {tuple(live.history_ref(record)): record for record in history_list}
    reviews = {}
    if refs:
        # Only those covering a record on this page: an object can have many changesets.
        covering = reduce(or_, (Q(history_refs__contains=[list(ref)]) for ref in refs))
        for changeset in _with_comments(changesets.filter(covering)):
            for ref in changeset.history_refs:
                reviews[tuple(ref)] = changeset
    unapplied = list(
        _with_comments(
            changesets.filter(
                mode=ChangeSet.Mode.HELD,
                status__in=(ChangeSet.Status.PENDING, ChangeSet.Status.REJECTED),
            )
        ).order_by("-created_on", "-pk")
    )
    viewable = {}
    for changeset in [*reviews.values(), *unapplied]:
        if changeset.pk not in viewable:
            viewable[changeset.pk] = review.can_view(user, changeset)
        changeset.viewable = viewable[changeset.pk]
    shown = set()
    for record in history_list:  # Newest first.
        changeset = reviews.get(tuple(live.history_ref(record)))
        record.review = changeset
        record.show_review_comments = changeset is not None and changeset.pk not in shown
        if changeset is not None:
            shown.add(changeset.pk)
    return {"review_enabled": True, "unapplied_changes": unapplied}

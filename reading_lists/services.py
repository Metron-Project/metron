"""Reading list permissions, item changes (single and bulk) and detail-page breakdowns."""

from contextlib import contextmanager

from django.db import IntegrityError, connection, models, transaction
from django.db.models import Count, Prefetch
from django.http import Http404
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from comicsdb.models.character import Character
from comicsdb.models.creator import Creator
from comicsdb.models.credits import ARTIST_ROLE_NAMES, WRITER_ROLE_NAMES, Credits, Role
from comicsdb.models.issue import Issue
from reading_lists.models import ReadingList, ReadingListItem, is_reading_list_editor
from reading_lists.signals import bulk_item_change

_ISSUE_TYPE_META = {
    "CORE": (_("Core"), "#3273dc"),
    "TIE_IN": (_("Tie-In"), "#f5b400"),
    "PROLOGUE": (_("Prologue"), "#3e8ed0"),
    "EPILOGUE": (_("Epilogue"), "#48c78e"),
}


# Featured creators are the writers and artists; each role is shown as "Writer" or "Artist".
_CREDIT_ROLE_NAMES = (*WRITER_ROLE_NAMES, *ARTIST_ROLE_NAMES)


_CREDIT_ROLE_DISPLAY = {
    **dict.fromkeys(WRITER_ROLE_NAMES, _("Writer")),
    **dict.fromkeys(ARTIST_ROLE_NAMES, _("Artist")),
}


def can_manage_reading_list(user, reading_list):
    """Check if a user can manage (edit/delete) a reading list.

    Users can manage a list if they are:
    - The owner of the list
    - Staff editing a Metron list
    - Member of 'reading list editor' group editing a Metron list
    """
    if reading_list.user_id == user.pk:
        return True
    return reading_list.is_owned_by_metron and is_reading_list_editor(user)


def can_assign_reading_list_to_metron(user):
    """Check if a user can reassign a reading list's owner to the Metron account.

    Allowed for staff or members of the 'reading list editor' group.
    """
    return is_reading_list_editor(user)


class MissingIssuesError(Exception):
    """Issues being added to a reading list were deleted after they were looked up."""

    def __init__(self, issue_ids):
        super().__init__(f"Issues no longer exist: {issue_ids}")
        self.issue_ids = issue_ids


@contextmanager
def issues_must_exist(issue_ids):
    """Insert reading list items for ``issue_ids`` inside this block.

    Django makes foreign keys DEFERRABLE INITIALLY DEFERRED, so an item pointing
    at an issue deleted after it was looked up would only fail at commit, as a
    500. The constraints are checked as the block ends instead, which also holds
    the issues' rows until commit; a deleted issue raises MissingIssuesError and
    the block's writes are rolled back.
    """
    try:
        with transaction.atomic():
            yield
            connection.check_constraints()
    except IntegrityError:
        found = set(Issue.objects.filter(pk__in=issue_ids).values_list("pk", flat=True))
        if missing := [pk for pk in issue_ids if pk not in found]:
            raise MissingIssuesError(missing) from None
        raise


def add_issues_to_reading_list(reading_list, candidate_issues, position):
    """Add issues not already in the list, ordered at the beginning or end.

    Existing items are shifted down when inserting at the beginning; otherwise
    new issues are appended after the current maximum order. Returns the number
    of issues actually added (issues already in the list are skipped).

    Runs in a transaction holding the list's lock (see lock_reading_list), so it
    can't clash with another change to the same list's items. Raises Http404 if
    the list has been deleted, and MissingIssuesError if any of the issues has.
    """
    with transaction.atomic():
        if not lock_reading_list(reading_list):
            raise Http404
        with issues_must_exist([issue.pk for issue in candidate_issues]):
            return _add_issues(reading_list, candidate_issues, position)


def _add_issues(reading_list, candidate_issues, position):
    existing_issue_ids = set(reading_list.reading_list_items.values_list("issue_id", flat=True))
    new_issues = [issue for issue in candidate_issues if issue.pk not in existing_issue_ids]

    if not new_issues:
        return 0

    if position == "beginning":
        start_order = 1
        existing_items = reading_list.reading_list_items.order_by("order", "pk")
        _renumber_items(existing_items, start=len(new_issues) + 1)
    else:
        max_order = (
            reading_list.reading_list_items.aggregate(models.Max("order"))["order__max"] or 0
        )
        start_order = max_order + 1

    ReadingListItem.objects.bulk_create(
        ReadingListItem(reading_list=reading_list, issue=issue, order=start_order + idx)
        for idx, issue in enumerate(new_issues)
    )
    # bulk_create skips the post_save signal that normally bumps this.
    ReadingList.objects.filter(pk=reading_list.pk).update(modified=timezone.now())
    return len(new_issues)


def _renumber_items(items, start=1):
    """Give ``items`` consecutive orders from ``start`` in one bulk update.

    Skips the post_save signal, so callers must bump the list's ``modified``.
    """
    changed = []
    for idx, item in enumerate(items, start=start):
        if item.order != idx:
            item.order = idx
            changed.append(item)
    if changed:
        ReadingListItem.objects.bulk_update(changed, ["order"])
    return changed


def lock_reading_list(reading_list):
    """Lock the list's row so concurrent changes to its items run one at a time.

    Must be called inside a transaction. Returns False if the list no longer exists.
    """
    locked = ReadingList.objects.select_for_update().filter(pk=reading_list.pk)
    return bool(list(locked.values_list("pk", flat=True)))


def remove_reading_list_item(item):
    """Delete ``item`` and renumber the rest of its list 1..n."""
    reading_list_id = item.reading_list_id
    item.delete()
    remaining = ReadingListItem.objects.filter(reading_list_id=reading_list_id).order_by(
        "order", "pk"
    )
    # item.delete() fires post_delete, which already bumps the list's modified.
    _renumber_items(remaining)


def move_reading_list_item(item, new_order):
    """Move ``item`` to position ``new_order`` (1-based) in its reading list.

    The list is renumbered 1..n around the moved item, so any gaps or ties in the
    existing orders are closed. A position past the end moves the item to the end.
    Returns the item's resulting order.
    """
    items = list(item.reading_list.reading_list_items.order_by("order", "pk"))
    items = [other for other in items if other.pk != item.pk]
    position = min(new_order, len(items) + 1)
    items.insert(position - 1, item)

    if _renumber_items(items):
        # bulk_update skips the post_save signal that normally bumps this.
        ReadingList.objects.filter(pk=item.reading_list_id).update(modified=timezone.now())
    item.order = position
    return position


class ItemSetMismatchError(Exception):
    """The ids given for a reading list's new order aren't exactly its items."""

    def __init__(self, unknown, missing):
        super().__init__(f"Unknown item ids: {unknown}; missing item ids: {missing}")
        self.unknown = unknown
        self.missing = missing


class UnknownItemsError(Exception):
    """Some of the item ids given aren't items of the reading list."""

    def __init__(self, item_ids):
        super().__init__(f"Items not on this list: {item_ids}")
        self.item_ids = item_ids


def _touch_reading_list(reading_list):
    ReadingList.objects.filter(pk=reading_list.pk).update(modified=timezone.now())


def set_reading_list_order(reading_list, item_ids):
    """Renumber ``reading_list``'s items 1..n in the order of ``item_ids``.

    ``item_ids`` must name every item of the list exactly once (the serializer
    rejects duplicates); otherwise ItemSetMismatchError names the ids that aren't
    on the list and the items that were left out. The caller holds the list's
    lock. ``modified`` is only bumped if an item actually moved.
    """
    items = {item.pk: item for item in reading_list.reading_list_items.only("pk", "order")}
    unknown = [pk for pk in item_ids if pk not in items]
    missing = sorted(items.keys() - set(item_ids))
    if unknown or missing:
        raise ItemSetMismatchError(unknown, missing)
    if _renumber_items([items[pk] for pk in item_ids]):
        # bulk_update skips the post_save signal that normally bumps this.
        _touch_reading_list(reading_list)


def set_reading_list_item_issue_types(reading_list, issue_types):
    """Set the issue type of several items of ``reading_list`` at once.

    ``issue_types`` maps item ids to issue type codes. Every id must be an item
    of this list, otherwise UnknownItemsError names the others and nothing is
    changed. The caller holds the list's lock. Returns the number of items whose
    issue type actually changed; ``modified`` is bumped once if any did.
    """
    items = list(
        reading_list.reading_list_items.filter(pk__in=issue_types).only("pk", "issue_type")
    )
    found = {item.pk for item in items}
    if unknown := [pk for pk in issue_types if pk not in found]:
        raise UnknownItemsError(unknown)
    changed = []
    for item in items:
        if item.issue_type != issue_types[item.pk]:
            item.issue_type = issue_types[item.pk]
            changed.append(item)
    if changed:
        ReadingListItem.objects.bulk_update(changed, ["issue_type"])
        # bulk_update skips the post_save signal that normally bumps this.
        _touch_reading_list(reading_list)
    return len(changed)


def remove_reading_list_items(reading_list, *, issue_ids=None, item_ids=None):
    """Delete the list's items matching ``issue_ids`` or ``item_ids``; renumber the rest.

    Give exactly one of the two. Ids that don't match an item of this list are
    skipped, so retrying a request is harmless. Returns ``(removed_count,
    skipped_ids)``, with the skipped ids de-duplicated, in the order given. The
    caller holds the list's lock.

    The per-row post_delete signal, which would bump the list's ``modified`` once
    per item, is suppressed for this list (see bulk_item_change); ``modified`` is
    bumped once instead.
    """
    field, ids = ("issue_id", issue_ids) if issue_ids is not None else ("pk", item_ids)
    ids = list(dict.fromkeys(ids))
    items = reading_list.reading_list_items.filter(**{f"{field}__in": ids})
    found = set(items.values_list(field, flat=True))
    removed_count = 0
    if found:
        with bulk_item_change(reading_list.pk):
            removed_count, _per_model = items.delete()
        remaining = reading_list.reading_list_items.only("pk", "order").order_by("order", "pk")
        _renumber_items(remaining)
        _touch_reading_list(reading_list)
    return removed_count, [pk for pk in ids if pk not in found]


def build_reading_list_breakdown_context(reading_list_items):
    """Compute issue-type/series/publisher breakdowns and featured creators/characters.

    ``reading_list_items`` must be a non-empty, pre-fetched sequence of
    ReadingListItem rows (as built by ReadingListDetailView.get_queryset).
    """
    type_counts = {}
    series_counts = {}
    publisher_counts = {}

    for item in reading_list_items:
        key = item.issue_type or ""
        if key:
            type_counts[key] = type_counts.get(key, 0) + 1

        series = item.issue.series
        s_entry = series_counts.setdefault(series.id, {"series": series, "count": 0})
        s_entry["count"] += 1

        publisher = series.publisher
        if publisher:
            p_entry = publisher_counts.setdefault(
                publisher.id, {"publisher": publisher, "count": 0}
            )
            p_entry["count"] += 1

    issue_type_breakdown = [
        {
            "key": k,
            "label": _ISSUE_TYPE_META[k][0],
            "color": _ISSUE_TYPE_META[k][1],
            "count": type_counts[k],
        }
        for k in ("CORE", "TIE_IN", "PROLOGUE", "EPILOGUE")
        if type_counts.get(k)
    ]

    series_breakdown = sorted(
        series_counts.values(),
        key=lambda e: (-e["count"], e["series"].name),
    )
    publisher_breakdown = sorted(
        publisher_counts.values(),
        key=lambda e: (-e["count"], e["publisher"].name),
    )

    issue_ids = [item.issue_id for item in reading_list_items]
    top6 = list(
        Creator.objects.filter(
            credits__issue_id__in=issue_ids,
            credits__role__name__in=_CREDIT_ROLE_NAMES,
        )
        .annotate(issue_count=Count("credits__issue", distinct=True))
        .order_by("-issue_count", "name")[:6]
    )
    creator_ids = [c.id for c in top6]
    role_map: dict[int, set[str]] = {}
    for credit in Credits.objects.filter(
        issue_id__in=issue_ids,
        creator_id__in=creator_ids,
        role__name__in=_CREDIT_ROLE_NAMES,
    ).prefetch_related(Prefetch("role", queryset=Role.objects.filter(name__in=_CREDIT_ROLE_NAMES))):
        for role in credit.role.all():
            role_map.setdefault(credit.creator_id, set()).add(role.name)

    featured_creators = [
        {
            "creator": c,
            "roles": ", ".join(
                sorted({str(_CREDIT_ROLE_DISPLAY.get(r, r)) for r in role_map.get(c.id, [])})
            ),
        }
        for c in top6
    ]

    top_characters = (
        Character.objects.filter(issues__in=issue_ids)
        .annotate(appearance_count=Count("issues", distinct=True))
        .order_by("-appearance_count", "name")[:12]
    )

    return {
        "issue_type_breakdown": issue_type_breakdown,
        "series_breakdown": series_breakdown,
        "publisher_breakdown": publisher_breakdown,
        "featured_creators": featured_creators,
        "top_characters": top_characters,
    }

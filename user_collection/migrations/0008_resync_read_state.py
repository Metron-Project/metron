from django.db import migrations
from django.db.models import F, OuterRef, Q, Subquery
from django.db.models.functions import Now


def resync_read_state(apps, schema_editor):
    """Make date_read the latest read date and is_read true on items with read dates.

    Until 0008, a backdated read overwrote date_read with an older date, and the
    edit form could mark an item unread while it still had read dates. Only the
    rows that are wrong change; their ``modified`` is bumped so API clients that
    sync with ``modified_gt`` pick up the corrected values. Items without read
    dates are left alone: they can legitimately be read with no date recorded.
    """
    CollectionItem = apps.get_model("user_collection", "CollectionItem")
    ReadDate = apps.get_model("user_collection", "ReadDate")
    latest = Subquery(
        ReadDate.objects.filter(collection_item=OuterRef("pk"))
        .order_by("-read_date")
        .values("read_date")[:1]
    )
    stale = (
        CollectionItem.objects.alias(latest=latest)
        .filter(latest__isnull=False)
        .filter(Q(is_read=False) | Q(date_read__isnull=True) | ~Q(date_read=F("latest")))
    )
    stale.update(date_read=latest, is_read=True, modified=Now())


class Migration(migrations.Migration):
    dependencies = [
        ("user_collection", "0007_unique_constraint_and_no_default_ordering"),
    ]

    operations = [
        migrations.RunPython(resync_read_state, migrations.RunPython.noop, elidable=True),
    ]

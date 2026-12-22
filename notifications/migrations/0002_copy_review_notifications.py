"""Copy the review system's notifications (``moderation.Notification``) into this app's
``Notification``, before moderation's own model is deleted.

Their kind gains the ``review.`` prefix (``approved`` becomes ``review.approved``), their
changeset becomes their target, and a tier change's new tier goes in ``data``. Reversed,
they are copied back.
"""

from django.db import migrations

BATCH_SIZE = 1000
PREFIX = "review."


def copy_forward(apps, schema_editor):
    old = apps.get_model("moderation", "Notification")
    new = apps.get_model("notifications", "Notification")
    content_type = apps.get_model("contenttypes", "ContentType")
    if not old.objects.exists():
        return
    changeset_type, _ = content_type.objects.get_or_create(
        app_label="moderation", model="changeset"
    )
    rows = []
    for row in old.objects.order_by("pk").iterator(chunk_size=BATCH_SIZE):
        rows.append(
            new(
                recipient_id=row.recipient_id,
                kind=PREFIX + row.kind,
                actor_id=row.actor_id,
                content_type=changeset_type if row.changeset_id is not None else None,
                object_id=row.changeset_id,
                data={"tier": row.tier} if row.tier is not None else {},
                created_on=row.created_on,
                read_at=row.read_at,
                emailed_at=row.emailed_at,
            )
        )
        if len(rows) >= BATCH_SIZE:
            new.objects.bulk_create(rows)
            rows = []
    new.objects.bulk_create(rows)


def copy_back(apps, schema_editor):
    old = apps.get_model("moderation", "Notification")
    new = apps.get_model("notifications", "Notification")
    rows = []
    review = new.objects.filter(kind__startswith=PREFIX).order_by("pk")
    for row in review.iterator(chunk_size=BATCH_SIZE):
        rows.append(
            old(
                recipient_id=row.recipient_id,
                kind=row.kind.removeprefix(PREFIX),
                actor_id=row.actor_id,
                changeset_id=row.object_id if row.content_type_id is not None else None,
                tier=row.data.get("tier"),
                created_on=row.created_on,
                read_at=row.read_at,
                emailed_at=row.emailed_at,
            )
        )
        if len(rows) >= BATCH_SIZE:
            old.objects.bulk_create(rows)
            rows = []
    old.objects.bulk_create(rows)
    review.delete()


class Migration(migrations.Migration):
    dependencies = [
        ("contenttypes", "0002_remove_content_type_name"),
        ("moderation", "0006_flag_outcome_notifications"),
        ("notifications", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(copy_forward, copy_back),
    ]

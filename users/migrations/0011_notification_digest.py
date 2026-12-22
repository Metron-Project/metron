from django.db import migrations, models


class Migration(migrations.Migration):
    """The review digest becomes the digest of all notifications (``notifications``).

    Renamed, so users keep their choice and when their last digest went out.
    """

    dependencies = [
        ("users", "0010_review_digest"),
    ]

    operations = [
        migrations.RenameField(
            model_name="customuser", old_name="review_digest", new_name="notification_digest"
        ),
        migrations.RenameField(
            model_name="customuser",
            old_name="review_digest_sent_at",
            new_name="notification_digest_sent_at",
        ),
        migrations.AlterField(
            model_name="customuser",
            name="notification_digest",
            field=models.CharField(
                choices=[("off", "Never"), ("daily", "Daily"), ("weekly", "Weekly")],
                default="off",
                help_text="Get an email listing your unread notifications.",
                max_length=6,
                verbose_name="Notification emails",
            ),
        ),
    ]

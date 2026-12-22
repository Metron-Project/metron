from django.db import migrations


class Migration(migrations.Migration):
    """Review notifications now live in the ``notifications`` app, which copied them."""

    dependencies = [
        ("moderation", "0006_flag_outcome_notifications"),
        ("notifications", "0002_copy_review_notifications"),
    ]

    operations = [
        migrations.DeleteModel(name="Notification"),
    ]

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("moderation", "0001_initial"),
    ]

    operations = [
        migrations.RenameField(
            model_name="changeset",
            old_name="base_modified",
            new_name="base_history_date",
        ),
    ]

"""Drop the tables of the removed ``django_nyt`` app and wiki notifications plugin.

Taking an app out of ``INSTALLED_APPS`` leaves its tables behind, so this removes them,
along with their migration records and content types (and so their permissions).

Each ``ArticleSubscription`` was a multi-table child of ``ArticlePlugin``, so its parent
``wiki_articleplugin`` rows are deleted first; they would otherwise be left with no child.

Every step allows for the tables not existing, e.g. in a database created after the
apps were removed. Not reversible: the apps' code is gone.
"""

from django.db import migrations

REMOVED_APPS = ("django_nyt", "wiki_notifications")

DROP_TABLES = """
DO $$
BEGIN
    IF to_regclass('wiki_notifications_articlesubscription') IS NOT NULL THEN
        DELETE FROM wiki_articleplugin
        WHERE id IN (
            SELECT articleplugin_ptr_id FROM wiki_notifications_articlesubscription
        );
    END IF;
END
$$;
DROP TABLE IF EXISTS wiki_notifications_articlesubscription CASCADE;
DROP TABLE IF EXISTS nyt_notification CASCADE;
DROP TABLE IF EXISTS nyt_subscription CASCADE;
DROP TABLE IF EXISTS nyt_settings CASCADE;
DROP TABLE IF EXISTS nyt_notificationtype CASCADE;
DELETE FROM django_migrations WHERE app IN ('django_nyt', 'wiki_notifications');
"""


def remove_content_types(apps, schema_editor):
    content_type = apps.get_model("contenttypes", "ContentType")
    content_type.objects.filter(app_label__in=REMOVED_APPS).delete()


class Migration(migrations.Migration):
    # Deleting a content type cascades to its permissions (and their group and user
    # links) and admin log entries, so those models must be in this migration's state.
    dependencies = [
        ("admin", "0003_logentry_add_action_flag_choices"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("users", "0010_review_digest"),
        ("wiki", "0003_mptt_upgrade"),
    ]

    operations = [
        migrations.RunSQL(DROP_TABLES, reverse_sql=migrations.RunSQL.noop),
        migrations.RunPython(remove_content_types, migrations.RunPython.noop),
    ]

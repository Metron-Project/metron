from django.db import migrations

# The tracked M2M fields of the models whose history began with ``populate_history``.
TRACKED_M2M_FIELDS = {
    "Issue": ("arcs", "characters", "teams", "universes", "reprints"),
    "Series": ("genres", "associated"),
    "Character": ("creators", "teams", "universes"),
    "Team": ("creators", "universes"),
}


def backfill_links(apps, schema_editor):
    """Add the links missing from objects' creation records.

    ``populate_history`` gave each object that existed before history was tracked a first
    record without its M2M links, so the object's next record looked as if it had added
    them all, and reverting that edit removed them.

    Only objects whose latest record is still that first one are filled in: no change to
    their links has been recorded since, so the current ones are what it should list. For
    the others, the links they had then can't be told from those added later.
    """
    quote = schema_editor.quote_name
    for model_name, field_names in TRACKED_M2M_FIELDS.items():
        model = apps.get_model("comicsdb", model_name)
        history = apps.get_model("comicsdb", f"Historical{model_name}")
        for field_name in field_names:
            field = model._meta.get_field(field_name)
            links_history = apps.get_model("comicsdb", f"Historical{model_name}_{field_name}")
            names = {
                "history": quote(history._meta.db_table),
                "links": quote(field.m2m_db_table()),
                "links_history": quote(links_history._meta.db_table),
                "source": quote(field.m2m_column_name()),
                "target": quote(field.m2m_reverse_name()),
            }
            schema_editor.execute(
                """
                INSERT INTO {links_history} (id, history_id, {source}, {target})
                SELECT link.id, latest.history_id, link.{source}, link.{target}
                FROM (
                    SELECT DISTINCT ON (id) id, history_id, history_type
                    FROM {history}
                    ORDER BY id, history_id DESC
                ) latest
                JOIN {links} link ON link.{source} = latest.id
                WHERE latest.history_type = '+'
                AND NOT EXISTS (
                    SELECT 1 FROM {links_history} recorded
                    WHERE recorded.history_id = latest.history_id
                    AND recorded.{target} = link.{target}
                )
                """.format(**names)  # noqa: S608
            )


class Migration(migrations.Migration):
    dependencies = [("comicsdb", "0065_attribution_history")]

    # Not undone: the links added can't be told from those recorded with the object.
    operations = [migrations.RunPython(backfill_links, migrations.RunPython.noop, elidable=True)]

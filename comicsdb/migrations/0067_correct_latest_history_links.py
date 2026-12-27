from django.db import migrations

# The tracked M2M fields of the models whose history began with ``populate_history``.
TRACKED_M2M_FIELDS = {
    "Issue": ("arcs", "characters", "teams", "universes", "reprints"),
    "Series": ("genres", "associated"),
    "Character": ("creators", "teams", "universes"),
    "Team": ("creators", "universes"),
}

CHANGE_REASON = "Corrected links that history had missed"


def correct_links(apps, schema_editor):
    """Add a record to each object whose latest one doesn't list its current links.

    Some link changes were once saved without a history record: those made from the other
    side of a reprint or an associated series, and those made by deleting what was linked.
    The object's next record then looks as if that edit had made them.

    The edits' own records are left as they are. The new record has no user, and the date
    of the one it corrects: a later date would count as an edit made since a held change
    was submitted, which could then not be approved.
    """
    for model_name, field_names in TRACKED_M2M_FIELDS.items():
        model = apps.get_model("comicsdb", model_name)
        history = apps.get_model("comicsdb", f"Historical{model_name}")
        fields = [
            _field_names(apps, schema_editor, model, model_name, name) for name in field_names
        ]
        with schema_editor.connection.cursor() as cursor:
            stale = set()
            for names in fields:
                stale.update(_stale_records(cursor, schema_editor, model, history, names))
            if stale:
                _add_records(cursor, schema_editor, history, fields, sorted(stale))


def _field_names(apps, schema_editor, model, model_name, field_name):
    quote = schema_editor.quote_name
    field = model._meta.get_field(field_name)
    links_history = apps.get_model("comicsdb", f"Historical{model_name}_{field_name}")
    return {
        "links": quote(field.m2m_db_table()),
        "links_history": quote(links_history._meta.db_table),
        "source": quote(field.m2m_column_name()),
        "target": quote(field.m2m_reverse_name()),
    }


def _stale_records(cursor, schema_editor, model, history, names):
    """The ids of the latest records whose snapshot of a field isn't its current links."""
    quote = schema_editor.quote_name
    cursor.execute(
        """
        WITH latest AS MATERIALIZED (
            SELECT DISTINCT ON (id) id, history_id, history_type
            FROM {history}
            ORDER BY id, history_id DESC
        ), current AS MATERIALIZED (
            SELECT latest.id, latest.history_id
            FROM latest JOIN {model} USING (id)
            WHERE latest.history_type <> '-'
        ), recorded AS MATERIALIZED (
            SELECT current.history_id, link.{target} AS target
            FROM current JOIN {links_history} link USING (history_id)
        ), actual AS MATERIALIZED (
            SELECT current.history_id, link.{target} AS target
            FROM current JOIN {links} link ON link.{source} = current.id
        )
        SELECT history_id FROM (SELECT * FROM recorded EXCEPT SELECT * FROM actual) extra
        UNION
        SELECT history_id FROM (SELECT * FROM actual EXCEPT SELECT * FROM recorded) missing
        """.format(  # noqa: S608
            history=quote(history._meta.db_table), model=quote(model._meta.db_table), **names
        )
    )
    return [history_id for (history_id,) in cursor.fetchall()]


def _add_records(cursor, schema_editor, history, fields, stale):
    """Copy each ``stale`` record, with the object's current links."""
    quote = schema_editor.quote_name
    table = quote(history._meta.db_table)
    replaced = {"history_id", "history_type", "history_user_id", "history_change_reason"}
    columns = ", ".join(
        quote(field.column)
        for field in history._meta.concrete_fields
        if field.column not in replaced
    )
    cursor.execute(
        f"""
        INSERT INTO {table} ({columns}, history_type, history_user_id, history_change_reason)
        SELECT {columns}, '~', NULL, %s FROM {table} WHERE history_id = ANY(%s)
        RETURNING history_id
        """,  # noqa: S608
        [CHANGE_REASON, stale],
    )
    added = [history_id for (history_id,) in cursor.fetchall()]
    for names in fields:
        cursor.execute(
            """
            INSERT INTO {links_history} (id, history_id, {source}, {target})
            SELECT link.id, added.history_id, link.{source}, link.{target}
            FROM {history} added JOIN {links} link ON link.{source} = added.id
            WHERE added.history_id = ANY(%s)
            """.format(history=table, **names),  # noqa: S608
            [added],
        )


class Migration(migrations.Migration):
    dependencies = [("comicsdb", "0066_backfill_first_history_links")]

    operations = [migrations.RunPython(correct_links, migrations.RunPython.noop, elidable=True)]

"""Which objects an ``m2m_changed`` signal actually linked or unlinked.

Django's ``pk_set`` doesn't always say: on ``pre_remove``/``post_remove`` it holds
every pk passed to ``remove()``, linked or not, and on ``pre_clear``/``post_clear``
it is ``None``. (On ``post_add`` it holds only the pks actually added.)
"""

_PENDING_ATTR = "_m2m_changed_pks"


def linked_pks(through, instance, reverse, pk_set=None, using=None):
    """Return the pks linked to ``instance`` through ``through``, limited to ``pk_set``
    unless it is ``None``. ``reverse`` is the signal's: True when ``instance`` is on
    the related side of the field."""
    owner = through._meta.auto_created
    field = next(f for f in owner._meta.many_to_many if f.remote_field.through is through)
    source, target = field.m2m_field_name(), field.m2m_reverse_field_name()
    if reverse:
        source, target = target, source
    rows = through._default_manager.using(using)
    pks = _linked_from(rows, source, target, instance.pk, pk_set)
    if field.remote_field.symmetrical:
        # Django writes both rows of a symmetrical link and removes both, so a
        # row in either direction counts, even if its mirror is missing.
        pks |= _linked_from(rows, target, source, instance.pk, pk_set)
    return pks


def _linked_from(rows, source, target, pk, pk_set):
    rows = rows.filter(**{source: pk})
    if pk_set is not None:
        rows = rows.filter(**{f"{target}__in": pk_set})
    return set(rows.values_list(target, flat=True))


def changed_pks(key, **signal):
    """Call from an ``m2m_changed`` receiver on every action, passing the signal's
    keyword arguments. Returns the set of pks actually added (``post_add``) or
    removed (``post_remove``/``post_clear``), and None for every other action.

    On ``pre_remove``/``pre_clear`` it notes which objects are linked, for the
    matching ``post_*`` to return. ``key`` names the receiver, so receivers on the
    same relation don't take each other's note.

    The note is a separate query from Django's delete. If another transaction
    commits a link between the two, the delete removes it but the note misses it,
    so that object isn't reported. Closing that gap would mean locking the whole
    relation (``select_for_update`` can't lock a row that doesn't exist yet), and
    bumping every pk passed to ``remove()`` instead reports objects that were never
    linked (#718). Two edits of one link at the same instant are rare enough, and a
    missed bump mild enough (a stale cached response until the next edit), to
    accept.
    """
    action, instance, sender = signal["action"], signal["instance"], signal["sender"]
    if action in ("pre_remove", "pre_clear"):
        pending = instance.__dict__.setdefault(_PENDING_ATTR, {})
        pending[key, sender] = linked_pks(
            sender, instance, signal["reverse"], signal["pk_set"], signal.get("using")
        )
        return None
    if action == "post_add":
        return set(signal["pk_set"] or ())
    if action in ("post_remove", "post_clear"):
        return instance.__dict__.get(_PENDING_ATTR, {}).pop((key, sender), set())
    return None

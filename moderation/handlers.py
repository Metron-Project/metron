"""Replay a submitted create or edit form.

A held change stores the form data a contributor submitted. When a reviewer approves it,
the same view's form and formsets are rebuilt from that data and saved on the
contributor's behalf, through the view's ``FormsetEditMixin`` methods, so a held change
goes through exactly the validation and save code a live one does.

Views are referenced by dotted path, because comicsdb views will themselves use the
moderation app.
"""

from django.core.exceptions import ObjectDoesNotExist
from django.utils.module_loading import import_string

_VIEWS = {
    "arc": "comicsdb.views.arc.Arc{action}",
    "character": "comicsdb.views.character.Character{action}",
    "creator": "comicsdb.views.creator.Creator{action}",
    "imprint": "comicsdb.views.imprint.Imprint{action}",
    "issue": "comicsdb.views.issue.Issue{action}",
    "publisher": "comicsdb.views.publisher.Publisher{action}",
    "series": "comicsdb.views.series.Series{action}",
    "team": "comicsdb.views.team.Team{action}",
    "universe": "comicsdb.views.universe.Universe{action}",
}
_ACTIONS = {"create": "Create", "update": "Update"}

#: Handler keys, e.g. "issue.update", mapped to the dotted path of the view to replay.
HANDLERS = {
    f"{model}.{action}": path.format(action=view_suffix)
    for model, path in _VIEWS.items()
    for action, view_suffix in _ACTIONS.items()
}


def handler_key(model, action):
    """Return the handler key for ``action`` ("create" or "update") on ``model``."""
    key = f"{model._meta.model_name}.{action}"
    if key not in HANDLERS:
        raise KeyError(f"No moderation handler for {key!r}")
    return key


def get_view_class(key):
    """Return the view class registered for handler ``key``."""
    return import_string(HANDLERS[key])


def bind_forms(key, data, files=None, instance=None):
    """Rebuild handler ``key``'s form and formsets from submitted data.

    Args:
        key: A handler key, e.g. "issue.update".
        data: The submitted POST data (a ``QueryDict`` or ``MultiValueDict``).
        files: The uploaded files, as a ``MultiValueDict``, if any.
        instance: The object being edited; ``None`` for a create. It is not changed: the
            form is bound to a fresh copy loaded from the database, which becomes
            ``view.object``.

    Returns:
        ``(view, form, formsets)``. ``form`` has already been validated: check
        ``form.is_valid()`` (which returns the stored result) and
        ``view.formsets_valid(form, formsets)``, then save inside a transaction with
        ``view.save_forms(form, formsets, user)``.

    Raises:
        ValueError: An update was given no instance, an instance of another model, or
            one no longer in the database (e.g. its object was deleted while the change
            was held), or a create was given one.
    """
    view_class = get_view_class(key)
    if view_class.creates_object and instance is not None:
        raise ValueError(f"{key!r} creates an object, so it takes no instance")
    if not view_class.creates_object and instance is None:
        raise ValueError(f"{key!r} updates an object, so it needs an instance")
    if instance is not None and type(instance) is not view_class.model:
        raise ValueError(
            f"{key!r} edits {view_class.model.__name__} objects, not {type(instance).__name__}"
        )
    if instance is not None:
        # Validating the form copies the submitted values onto its instance, so use a
        # fresh copy rather than the caller's object, which may be saved again later.
        try:
            instance = type(instance)._default_manager.get(pk=instance.pk)
        except ObjectDoesNotExist as exc:
            raise ValueError(f"{key!r}: the object being updated no longer exists") from exc
    view = view_class()
    view.object = instance
    form = view.get_form_class()(data=data, files=files, instance=instance)
    # Validate the form first, as the live views do: that copies its data onto
    # ``instance``, so formsets that validate when built (e.g. variant UPCs, which depend
    # on the issue's cover date) see the submitted values, not the saved ones.
    form.is_valid()
    formsets = view.get_formsets(data, files)
    return view, form, formsets

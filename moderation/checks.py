"""System checks for the moderation settings."""

from collections.abc import Mapping

from django.apps import apps
from django.conf import settings
from django.core.checks import Error, register

from moderation import conf
from moderation.models import Tier

#: The largest accuracy the ``ContributorProfile.accuracy`` column (a SmallIntegerField)
#: can store.
MAX_STORED_ACCURACY = 32_767


def _is_number(value):
    return isinstance(value, int | float) and not isinstance(value, bool)


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _valid_tier_entry(entry):
    try:
        tier, min_points, min_accuracy = entry
    except TypeError, ValueError:
        return False
    return (
        isinstance(tier, int)
        and not isinstance(tier, bool)
        and tier in Tier.values
        and _is_number(min_points)
        and _is_number(min_accuracy)
    )


def _model_exists(label):
    try:
        apps.get_model(label)
    except LookupError, ValueError:
        return False
    return True


def _check_tiers():
    hint = (
        "MODERATION['TIERS'] must be a list or tuple of (tier, minimum points, minimum "
        f"accuracy) entries, with tier one of {Tier.values} and numeric minimums."
    )
    tiers = conf.get("TIERS")
    if not isinstance(tiers, list | tuple):
        # Not a set or generator: those skip the range checks, and a generator would be
        # used up here, leaving compute_tier no tiers.
        return [Error(f"Invalid MODERATION['TIERS']: {tiers!r}.", hint=hint, id="moderation.E001")]
    return [
        Error(f"Invalid MODERATION['TIERS'] entry: {entry!r}.", hint=hint, id="moderation.E001")
        for entry in tiers
        if not _valid_tier_entry(entry)
    ]


def _check_high_impact_models():
    hint = (
        "MODERATION['HIGH_IMPACT_MODELS'] must be a list or tuple of model labels, "
        'e.g. ("comicsdb.series",).'
    )
    labels = conf.get("HIGH_IMPACT_MODELS")
    if not isinstance(labels, list | tuple):
        # A plain string would make ``in`` a substring test.
        return [
            Error(
                f"Invalid MODERATION['HIGH_IMPACT_MODELS']: {labels!r}.",
                hint=hint,
                id="moderation.E002",
            )
        ]
    return [
        Error(
            f"MODERATION['HIGH_IMPACT_MODELS'] names an unknown model: {label!r}.",
            hint=hint,
            id="moderation.E002",
        )
        for label in labels
        if not isinstance(label, str) or not _model_exists(label)
    ]


def _check_keys(overrides):
    return [
        Error(
            f"Unknown MODERATION setting: {key!r}.",
            hint=f"Known settings: {', '.join(sorted(conf.DEFAULTS))}.",
            id="moderation.E004",
        )
        for key in overrides
        if key not in conf.DEFAULTS
    ]


def _numeric_names():
    """Settings whose default is a number (points, accuracy, penalties)."""
    return sorted(name for name, value in conf.DEFAULTS.items() if _is_number(value))


def _check_numbers():
    # They are added to integer columns (points, accuracy), so whole numbers only.
    return [
        Error(
            f"MODERATION[{name!r}] must be a whole number, not {conf.get(name)!r}.",
            id="moderation.E005",
        )
        for name in _numeric_names()
        if not _is_int(conf.get(name))
    ]


def _range_error(message):
    return Error(message, id="moderation.E006")


def _check_ranges():
    """Values of the right type that would still break scoring or make a tier unreachable.

    Only settings that passed the type checks are looked at.
    """
    errors = []
    values = {name: conf.get(name) for name in _numeric_names()}
    ints = {name: value for name, value in values.items() if _is_int(value)}
    errors += [
        _range_error(f"MODERATION[{name!r}] must not be negative, not {value!r}.")
        for name, value in ints.items()
        if value < 0
    ]
    if ints.get("ACCURACY_BONUS_EVERY") == 0:
        # A divisor: accuracy gains 1 for every ACCURACY_BONUS_EVERY points.
        errors.append(_range_error("MODERATION['ACCURACY_BONUS_EVERY'] must be above 0."))
    # Before the ACCURACY_MAX checks, so it is reported even if ACCURACY_MAX is invalid.
    for name in ("ACCURACY_START", "ACCURACY_MAX"):
        if ints.get(name, 0) > MAX_STORED_ACCURACY:
            errors.append(
                _range_error(
                    f"MODERATION[{name!r}] ({ints[name]}) is above {MAX_STORED_ACCURACY}, "
                    "the most the accuracy column can store."
                )
            )
    accuracy_max = ints.get("ACCURACY_MAX")
    if accuracy_max is None:
        return errors
    start = ints.get("ACCURACY_START")
    if start is not None and start > accuracy_max:
        errors.append(
            _range_error(
                f"MODERATION['ACCURACY_START'] ({start}) is above ACCURACY_MAX ({accuracy_max})."
            )
        )
    tiers = conf.get("TIERS")
    if isinstance(tiers, list | tuple):
        for entry in tiers:
            if not _valid_tier_entry(entry):
                continue  # Already reported as E001.
            _tier, min_points, min_accuracy = entry
            if min_points < 0 or min_accuracy < 0:
                errors.append(
                    _range_error(f"MODERATION['TIERS'] entry {entry!r} has a negative minimum.")
                )
            elif min_accuracy > accuracy_max:
                errors.append(
                    _range_error(
                        f"MODERATION['TIERS'] entry {entry!r} needs accuracy above "
                        f"ACCURACY_MAX ({accuracy_max}), so no one can reach it."
                    )
                )
    return errors


@register()
def check_settings(app_configs, **kwargs):
    """Check ``settings.MODERATION``, so a mistake there is reported by ``manage.py``
    commands (``check``, ``migrate``, ``runserver``) rather than found when a contributor
    reaches a bad tier or edits a model it was meant to cover.

    Django doesn't run system checks when a WSGI server (gunicorn) starts, so a deploy
    only catches these if it runs one of those commands first.
    """
    overrides = getattr(settings, "MODERATION", {})
    if not isinstance(overrides, Mapping):
        return [
            Error(
                f"settings.MODERATION must be a dict, not {type(overrides).__name__}.",
                hint='e.g. MODERATION = {"TIERS": (...)}',
                id="moderation.E003",
            )
        ]
    return (
        _check_keys(overrides)
        + _check_tiers()
        + _check_high_impact_models()
        + _check_numbers()
        + _check_ranges()
    )

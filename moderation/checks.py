"""System checks for the moderation settings."""

from collections.abc import Mapping

from django.apps import apps
from django.conf import settings
from django.core.checks import Error, register

from moderation import conf
from moderation.models import Tier


def _is_number(value):
    return isinstance(value, int | float) and not isinstance(value, bool)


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
        "MODERATION['TIERS'] must be a sequence of (tier, minimum points, minimum "
        f"accuracy) entries, with tier one of {Tier.values} and numeric minimums."
    )
    tiers = conf.get("TIERS")
    try:
        entries = list(tiers)
    except TypeError:
        return [Error(f"Invalid MODERATION['TIERS']: {tiers!r}.", hint=hint, id="moderation.E001")]
    return [
        Error(f"Invalid MODERATION['TIERS'] entry: {entry!r}.", hint=hint, id="moderation.E001")
        for entry in entries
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


def _check_numbers():
    # Every setting whose default is a number (points, accuracy, penalties).
    names = sorted(name for name, value in conf.DEFAULTS.items() if _is_number(value))
    return [
        Error(
            f"MODERATION[{name!r}] must be a number, not {conf.get(name)!r}.",
            id="moderation.E005",
        )
        for name in names
        if not _is_number(conf.get(name))
    ]


@register()
def check_settings(app_configs, **kwargs):
    """Check ``settings.MODERATION``, so a mistake there fails at startup rather than
    when a contributor reaches a bad tier or edits a model it was meant to cover.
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
    return _check_keys(overrides) + _check_tiers() + _check_high_impact_models() + _check_numbers()

"""System checks for the moderation settings."""

from django.core.checks import Error, register

from moderation import conf
from moderation.models import Tier


def _valid_tier_entry(entry):
    try:
        tier, min_points, min_accuracy = entry
    except TypeError, ValueError:
        return False
    numbers = (min_points, min_accuracy)
    return tier in Tier.values and all(
        isinstance(n, int | float) and not isinstance(n, bool) for n in numbers
    )


@register()
def check_tiers(app_configs, **kwargs):
    """``TIERS`` must be a sequence of ``(tier, minimum points, minimum accuracy)``, with
    a known tier and numeric minimums, or ``compute_tier`` fails when it reaches them.
    """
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

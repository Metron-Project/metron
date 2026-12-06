"""System checks for the moderation settings."""

from django.core.checks import Error, register

from moderation import conf
from moderation.models import Tier


@register()
def check_tiers(app_configs, **kwargs):
    """Every ``TIERS`` entry must be ``(tier, minimum points, minimum accuracy)`` for a
    known tier, or ``compute_tier`` fails once a contributor reaches it.
    """
    errors = []
    for entry in conf.get("TIERS"):
        try:
            tier, _min_points, _min_accuracy = entry
        except TypeError, ValueError:
            valid = False
        else:
            valid = tier in Tier.values
        if not valid:
            errors.append(
                Error(
                    f"Invalid MODERATION['TIERS'] entry: {entry!r}.",
                    hint=(
                        "Each entry must be (tier, minimum points, minimum accuracy), "
                        f"with tier one of {Tier.values}."
                    ),
                    id="moderation.E001",
                )
            )
    return errors

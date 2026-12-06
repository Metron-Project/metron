"""Moderation settings, with defaults for anything ``settings.MODERATION`` leaves out.

The numbers come from discussion #690 and are expected to be tuned once the review
system has run in production for a while, so any of them can be overridden with
``settings.MODERATION`` rather than being fixed in code or the database.
"""

from django.conf import settings

DEFAULTS = {
    # (tier, minimum points, minimum accuracy). T0 needs nothing.
    "TIERS": (
        (1, 1_000, 90),
        (2, 10_000, 95),
        (3, 50_000, 95),
    ),
    # Points for an approved review: per changed field, and per related record (credit,
    # variant, attribution, ...) added or changed.
    "POINTS_PER_FIELD": 1,
    "POINTS_PER_RELATED_RECORD": 1,
    # Accuracy starts at ACCURACY_START, never exceeds ACCURACY_MAX, and gains 1 for
    # every ACCURACY_BONUS_EVERY points earned.
    "ACCURACY_START": 100,
    "ACCURACY_MAX": 100,
    "ACCURACY_BONUS_EVERY": 100,
    # Accuracy lost for a rejected or reverted review, an approved change later flagged
    # as wrong, and a review decision flagged as wrong.
    "PENALTY_REJECTED": 1,
    "PENALTY_FLAGGED_CHANGE": 2,
    "PENALTY_FLAGGED_DECISION": 3,
    # Models ("app_label.model_name") whose changes are always held for approval and can
    # only be reviewed at the top tier. Editing one can update ``modified`` on every issue
    # under it, which clears caches and makes ``modified_gt`` syncs re-download them.
    "HIGH_IMPACT_MODELS": ("comicsdb.publisher", "comicsdb.series", "comicsdb.imprint"),
}


def get(name):
    """Return the moderation setting ``name``."""
    return getattr(settings, "MODERATION", {}).get(name, DEFAULTS[name])


def enabled():
    """Whether the review system is switched on (``settings.MODERATION_ENABLED``)."""
    return getattr(settings, "MODERATION_ENABLED", False)


def exempt_superusers():
    """Whether superusers' edits skip moderation (``MODERATION_EXEMPT_SUPERUSERS``)."""
    return getattr(settings, "MODERATION_EXEMPT_SUPERUSERS", True)

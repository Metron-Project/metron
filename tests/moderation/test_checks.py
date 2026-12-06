import pytest

from moderation.checks import check_settings


def _error_ids(settings, **overrides):
    settings.MODERATION = overrides
    return [error.id for error in check_settings(None)]


def test_defaults_pass():
    assert check_settings(None) == []


def test_unknown_tier_is_an_error(settings):
    settings.MODERATION = {"TIERS": ((1, 1_000, 90), (4, 100_000, 99))}
    errors = check_settings(None)
    assert [error.id for error in errors] == ["moderation.E001"]
    assert "(4, 100000, 99)" in errors[0].msg


@pytest.mark.parametrize(
    "tiers",
    [
        ((1, 1_000),),
        ((1, "1000", 90),),
        ((1, 1_000, None),),
        ((1, True, 90),),
        ((True, 1_000, 90),),
        None,
        5,
        {(1, 1_000, 90)},
        ((1, 1_000, 90) for _ in range(1)),
    ],
    ids=[
        "short",
        "str_points",
        "none_accuracy",
        "bool_points",
        "bool_tier",
        "none",
        "not_iterable",
        "set",
        "generator",
    ],
)
def test_malformed_tiers_are_errors(settings, tiers):
    assert _error_ids(settings, TIERS=tiers) == ["moderation.E001"]


def test_high_impact_models_pass(settings):
    assert _error_ids(settings, HIGH_IMPACT_MODELS=["comicsdb.series", "comicsdb.issue"]) == []


@pytest.mark.parametrize(
    "labels",
    ["comicsdb.series", ("comicsdb.serie",), ("series",), (None,)],
    ids=["string", "misspelled", "no_app_label", "not_a_string"],
)
def test_bad_high_impact_models_are_errors(settings, labels):
    assert _error_ids(settings, HIGH_IMPACT_MODELS=labels) == ["moderation.E002"]


def test_moderation_must_be_a_dict(settings):
    settings.MODERATION = [("TIERS", ())]
    assert [error.id for error in check_settings(None)] == ["moderation.E003"]


def test_unknown_key_is_an_error(settings):
    assert _error_ids(settings, TIER=((1, 10, 50),)) == ["moderation.E004"]


@pytest.mark.parametrize(
    "name", ["ACCURACY_START", "ACCURACY_MAX", "POINTS_PER_FIELD", "PENALTY_REJECTED"]
)
@pytest.mark.parametrize("value", ["100", None, True, 1.5], ids=["str", "none", "bool", "float"])
def test_numeric_settings_must_be_numbers(settings, name, value):
    assert _error_ids(settings, **{name: value}) == ["moderation.E005"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"ACCURACY_BONUS_EVERY": 0},
        {"POINTS_PER_FIELD": -1},
        {"PENALTY_REJECTED": -2},
        {"ACCURACY_START": 101},
        {"TIERS": ((1, 1_000, 101),)},
        {"TIERS": ((1, -1, 90),)},
    ],
    ids=[
        "bonus_every_zero",
        "negative_points",
        "negative_penalty",
        "start_above_max",
        "tier_unreachable",
        "tier_negative",
    ],
)
def test_out_of_range_settings_are_errors(settings, overrides):
    assert _error_ids(settings, **overrides) == ["moderation.E006"]


def test_lower_accuracy_max_is_checked_against_tiers(settings):
    # The default tiers need up to 95 accuracy.
    ids = _error_ids(settings, ACCURACY_MAX=90, ACCURACY_START=90)
    assert ids == ["moderation.E006", "moderation.E006"]


def test_accuracy_above_column_limit_is_an_error(settings):
    ids = _error_ids(settings, ACCURACY_START=40_000, ACCURACY_MAX=40_000)
    assert ids == ["moderation.E006", "moderation.E006"]


def test_oversized_accuracy_start_reported_with_invalid_max(settings):
    ids = _error_ids(settings, ACCURACY_MAX=100.0, ACCURACY_START=40_000)
    assert sorted(ids) == ["moderation.E005", "moderation.E006"]

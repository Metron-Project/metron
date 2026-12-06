import pytest

from moderation.checks import check_tiers


def test_default_tiers_pass():
    assert check_tiers(None) == []


def test_unknown_tier_is_an_error(settings):
    settings.MODERATION = {"TIERS": ((1, 1_000, 90), (4, 100_000, 99))}
    errors = check_tiers(None)
    assert [error.id for error in errors] == ["moderation.E001"]
    assert "(4, 100000, 99)" in errors[0].msg


@pytest.mark.parametrize(
    "tiers",
    [((1, 1_000),), ((1, "1000", 90),), ((1, 1_000, None),), ((1, True, 90),), None, 5],
    ids=["short", "str_points", "none_accuracy", "bool_points", "none", "not_iterable"],
)
def test_malformed_tiers_are_errors(settings, tiers):
    settings.MODERATION = {"TIERS": tiers}
    assert [error.id for error in check_tiers(None)] == ["moderation.E001"]

from moderation.checks import check_tiers


def test_default_tiers_pass():
    assert check_tiers(None) == []


def test_unknown_tier_is_an_error(settings):
    settings.MODERATION = {"TIERS": ((1, 1_000, 90), (4, 100_000, 99))}
    errors = check_tiers(None)
    assert [error.id for error in errors] == ["moderation.E001"]
    assert "(4, 100000, 99)" in errors[0].msg


def test_malformed_entry_is_an_error(settings):
    settings.MODERATION = {"TIERS": ((1, 1_000),)}
    assert [error.id for error in check_tiers(None)] == ["moderation.E001"]

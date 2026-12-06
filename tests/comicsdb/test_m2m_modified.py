"""Many-to-many changes bump `modified` only on objects actually linked or unlinked (#718).

Django's m2m_changed pk_set holds every pk passed to remove(), linked or not, and is
None for clear(), so the handlers in comicsdb/signals.py use changed_pks() instead.
"""

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.utils import timezone

from comicsdb.m2m_changes import changed_pks, linked_pks
from comicsdb.models import Credits, Genre, Issue, Series


def _age(*objs):
    """Set each object's `modified` a day back, and return that time."""
    past = timezone.now() - timedelta(days=1)
    for obj in objs:
        type(obj).objects.filter(pk=obj.pk).update(modified=past)
    return past


def _modified(obj):
    return type(obj).objects.values_list("modified", flat=True).get(pk=obj.pk)


@pytest.fixture
def bumps():
    """Cache version bumps from comicsdb/signals.py. The counters themselves are
    shared by every test worker, so tests check the calls instead."""
    with patch("comicsdb.signals.bump_model_version") as mock:
        yield mock


@pytest.fixture
def other_issue(basic_issue, fc_series):
    return Issue.objects.create(
        series=fc_series,
        number="2",
        slug="final-crisis-2",
        cover_date=basic_issue.cover_date,
        edited_by=basic_issue.edited_by,
        created_by=basic_issue.created_by,
    )


@pytest.fixture
def other_series(fc_series, dc_comics, single_issue_type):
    return Series.objects.create(
        name="Batman",
        slug="batman",
        publisher=dc_comics,
        volume="1",
        year_began=1940,
        series_type=single_issue_type,
        edited_by=fc_series.edited_by,
        created_by=fc_series.created_by,
    )


# linked_pks / changed_pks


def test_linked_pks_both_directions(basic_issue, wwh_arc, fc_arc):
    basic_issue.arcs.add(wwh_arc)
    through = Issue.arcs.through

    assert linked_pks(through, basic_issue, False) == {wwh_arc.pk}
    assert linked_pks(through, basic_issue, False, {fc_arc.pk}) == set()
    assert linked_pks(through, wwh_arc, True) == {basic_issue.pk}


def test_changed_pks_ignores_pre_add(basic_issue, wwh_arc):
    signal = {
        "sender": Issue.arcs.through,
        "instance": basic_issue,
        "action": "pre_add",
        "reverse": False,
        "pk_set": {wwh_arc.pk},
    }
    assert changed_pks("test", **signal) is None


# Issue.arcs (and characters/teams, which share the handler)


def test_issue_arc_remove_unlinked_changes_nothing(basic_issue, wwh_arc, bumps):
    past = _age(basic_issue, wwh_arc)

    basic_issue.arcs.remove(wwh_arc)

    assert _modified(basic_issue) == past
    assert _modified(wwh_arc) == past
    bumps.assert_not_called()


def test_issue_arc_remove_from_arc_side_unlinked_changes_nothing(basic_issue, wwh_arc):
    past = _age(basic_issue, wwh_arc)

    wwh_arc.issues.remove(basic_issue)

    assert _modified(basic_issue) == past
    assert _modified(wwh_arc) == past


def test_issue_arc_remove_touches_only_linked(basic_issue, wwh_arc, fc_arc):
    basic_issue.arcs.add(wwh_arc)
    past = _age(basic_issue, wwh_arc, fc_arc)

    basic_issue.arcs.remove(wwh_arc, fc_arc)

    assert _modified(basic_issue) > past
    assert _modified(wwh_arc) > past
    assert _modified(fc_arc) == past


def test_issue_arc_add_already_linked_changes_nothing(basic_issue, wwh_arc):
    basic_issue.arcs.add(wwh_arc)
    past = _age(basic_issue, wwh_arc)

    basic_issue.arcs.add(wwh_arc)

    assert _modified(basic_issue) == past
    assert _modified(wwh_arc) == past


def test_issue_arc_clear_touches_cleared_arcs(basic_issue, wwh_arc, fc_arc):
    """clear() from the issue side now bumps the arcs it unlinked as well."""
    basic_issue.arcs.add(wwh_arc)
    past = _age(basic_issue, wwh_arc, fc_arc)

    basic_issue.arcs.clear()

    assert _modified(basic_issue) > past
    assert _modified(wwh_arc) > past
    assert _modified(fc_arc) == past


def test_issue_arc_clear_with_nothing_linked_changes_nothing(basic_issue):
    past = _age(basic_issue)

    basic_issue.arcs.clear()

    assert _modified(basic_issue) == past


def test_arc_clear_touches_cleared_issues(basic_issue, other_issue, wwh_arc):
    basic_issue.arcs.add(wwh_arc)
    past = _age(basic_issue, other_issue, wwh_arc)

    wwh_arc.issues.clear()

    assert _modified(wwh_arc) > past
    assert _modified(basic_issue) > past
    assert _modified(other_issue) == past


# Issue.universes


def test_issue_universe_remove_unlinked_changes_nothing(basic_issue, earth_2_universe, bumps):
    past = _age(basic_issue)

    basic_issue.universes.remove(earth_2_universe)

    assert _modified(basic_issue) == past
    bumps.assert_not_called()


def test_issue_universe_remove_linked_touches_issue(basic_issue, earth_2_universe):
    basic_issue.universes.add(earth_2_universe)
    past = _age(basic_issue)

    earth_2_universe.issues.remove(basic_issue)

    assert _modified(basic_issue) > past


# Issue.reprints


def test_reprint_remove_unlinked_changes_nothing(basic_issue, other_issue, bumps):
    past = _age(basic_issue, other_issue)

    basic_issue.reprints.remove(other_issue)

    assert _modified(basic_issue) == past
    assert _modified(other_issue) == past
    bumps.assert_not_called()


def test_reprint_remove_linked_touches_both(basic_issue, other_issue):
    basic_issue.reprints.add(other_issue)
    past = _age(basic_issue, other_issue)

    other_issue.reprints.remove(basic_issue)

    assert _modified(basic_issue) > past
    assert _modified(other_issue) > past


def test_reprint_clear_touches_both(basic_issue, other_issue):
    basic_issue.reprints.add(other_issue)
    past = _age(basic_issue, other_issue)

    basic_issue.reprints.clear()

    assert _modified(basic_issue) > past
    assert _modified(other_issue) > past


# Series.associated


def test_associated_remove_unlinked_changes_nothing(fc_series, other_series, bumps):
    past = _age(fc_series, other_series)

    fc_series.associated.remove(other_series)

    assert _modified(fc_series) == past
    assert _modified(other_series) == past
    bumps.assert_not_called()


def test_associated_remove_linked_touches_both(fc_series, other_series):
    fc_series.associated.add(other_series)
    past = _age(fc_series, other_series)

    fc_series.associated.remove(other_series)

    assert _modified(fc_series) > past
    assert _modified(other_series) > past


# Owner-only relations: Character.creators/teams/universes, Team.*, Series.genres


def test_character_creator_remove_unlinked_changes_nothing(superman, john_byrne, bumps):
    past = _age(superman)

    superman.creators.remove(john_byrne)
    john_byrne.characters.remove(superman)

    assert _modified(superman) == past
    bumps.assert_not_called()


def test_character_creator_clear_from_creator_side_touches_characters(superman, batman, john_byrne):
    superman.creators.add(john_byrne)
    past = _age(superman, batman)

    john_byrne.characters.clear()

    assert _modified(superman) > past
    assert _modified(batman) == past


def test_series_genre_remove_unlinked_changes_nothing(fc_series):
    genre = Genre.objects.create(name="Horror")
    past = _age(fc_series)

    fc_series.genres.remove(genre)

    assert _modified(fc_series) == past


def test_series_genre_remove_linked_touches_series(fc_series):
    genre = Genre.objects.create(name="Horror")
    fc_series.genres.add(genre)
    past = _age(fc_series)

    fc_series.genres.remove(genre)

    assert _modified(fc_series) > past


# Credits.role


def test_credit_role_remove_unlinked_changes_nothing(basic_issue, john_byrne, writer):
    credit = Credits.objects.create(issue=basic_issue, creator=john_byrne)
    past = _age(basic_issue)

    credit.role.remove(writer)

    assert _modified(basic_issue) == past


def test_credit_role_add_touches_issue(basic_issue, john_byrne, writer):
    credit = Credits.objects.create(issue=basic_issue, creator=john_byrne)
    past = _age(basic_issue)

    credit.role.add(writer)

    assert _modified(basic_issue) > past


# Receivers on the same relation keep separate notes


def test_reprint_history_and_modified_both_see_removal(basic_issue, other_issue):
    """The history class and the modified handler both use changed_pks on reprints."""
    basic_issue.reprints.add(other_issue)
    past = _age(other_issue)
    history_count = other_issue.history.count()

    basic_issue.reprints.remove(other_issue)

    assert _modified(other_issue) > past
    assert other_issue.history.count() == history_count + 1


@pytest.fixture
def no_history(settings):
    """django-simple-history can't record a Credits.role change made from the Role
    side (it tries to save a record on the Role, which has no history), so these
    tests turn history off to reach the modified handler."""
    settings.SIMPLE_HISTORY_ENABLED = False


def test_credit_role_change_from_role_side_touches_issue(
    basic_issue, john_byrne, writer, no_history
):
    credit = Credits.objects.create(issue=basic_issue, creator=john_byrne)
    past = _age(basic_issue)

    writer.credits_set.add(credit)

    assert _modified(basic_issue) > past

    past = _age(basic_issue)

    writer.credits_set.clear()

    assert _modified(basic_issue) > past


def test_credit_role_remove_from_role_side_unlinked_changes_nothing(
    basic_issue, john_byrne, writer, no_history
):
    credit = Credits.objects.create(issue=basic_issue, creator=john_byrne)
    past = _age(basic_issue)

    writer.credits_set.remove(credit)

    assert _modified(basic_issue) == past


# Symmetrical relations with a one-way row (its mirror missing)


def _one_way_reprint(from_issue, to_issue):
    Issue.reprints.through.objects.create(from_issue=from_issue, to_issue=to_issue)


def test_linked_pks_symmetrical_counts_one_way_row(basic_issue, other_issue):
    _one_way_reprint(other_issue, basic_issue)

    assert linked_pks(Issue.reprints.through, basic_issue, False) == {other_issue.pk}


def test_reprint_remove_one_way_row_touches_both(basic_issue, other_issue):
    """remove() deletes a row in either direction, so both issues are bumped."""
    _one_way_reprint(other_issue, basic_issue)
    past = _age(basic_issue, other_issue)

    basic_issue.reprints.remove(other_issue)

    assert not Issue.reprints.through.objects.exists()
    assert _modified(basic_issue) > past
    assert _modified(other_issue) > past


def test_associated_clear_one_way_row_touches_both(fc_series, other_series):
    Series.associated.through.objects.create(from_series=other_series, to_series=fc_series)
    past = _age(fc_series, other_series)

    fc_series.associated.clear()

    assert not Series.associated.through.objects.exists()
    assert _modified(fc_series) > past
    assert _modified(other_series) > past

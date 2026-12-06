"""M2M changes made from the reverse side are recorded on the field's owners (#720).

E.g. ``arc.issues.add(issue)`` changes ``Issue.arcs``, so the issue's history records
it, not the Arc's.
"""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from comicsdb.models import Credits


@pytest.fixture
def credit(basic_issue, john_byrne):
    return Credits.objects.create(issue=basic_issue, creator=john_byrne)


def test_arc_side_add_recorded_on_issue(basic_issue, wwh_arc):
    issue_count = basic_issue.history.count()
    arc_count = wwh_arc.history.count()

    wwh_arc.issues.add(basic_issue)

    assert basic_issue.history.count() == issue_count + 1
    assert wwh_arc.history.count() == arc_count
    record = basic_issue.history.first()
    assert [row.arc_id for row in record.arcs.all()] == [wwh_arc.pk]


def test_arc_side_remove_and_clear_recorded_on_issues(basic_issue, wwh_arc):
    wwh_arc.issues.add(basic_issue)
    count = basic_issue.history.count()

    wwh_arc.issues.remove(basic_issue)

    assert basic_issue.history.count() == count + 1
    assert not basic_issue.history.first().arcs.exists()

    wwh_arc.issues.add(basic_issue)
    count = basic_issue.history.count()

    wwh_arc.issues.clear()

    assert basic_issue.history.count() == count + 1
    assert not basic_issue.history.first().arcs.exists()


def test_arc_side_remove_unlinked_records_nothing(basic_issue, wwh_arc):
    issue_count = basic_issue.history.count()
    arc_count = wwh_arc.history.count()

    wwh_arc.issues.remove(basic_issue)
    wwh_arc.issues.clear()

    assert basic_issue.history.count() == issue_count
    assert wwh_arc.history.count() == arc_count


def test_reverse_side_record_gets_user_reason_and_date(basic_issue, wwh_arc, create_user):
    user = create_user()
    wwh_arc._history_user = user
    wwh_arc._change_reason = "Linked from the arc"
    past = timezone.now() - timedelta(days=30)
    wwh_arc._history_date = past

    wwh_arc.issues.add(basic_issue)

    # history.first() orders by date, so a backdated record isn't first.
    record = basic_issue.history.latest("history_id")
    assert record.history_user == user
    assert record.history_change_reason == "Linked from the arc"
    assert record.history_date == past


def test_forward_side_still_recorded_on_owner(basic_issue, wwh_arc):
    issue_count = basic_issue.history.count()
    arc_count = wwh_arc.history.count()

    basic_issue.arcs.add(wwh_arc)

    assert basic_issue.history.count() == issue_count + 1
    assert wwh_arc.history.count() == arc_count


def test_creator_side_add_recorded_on_character(superman, john_byrne):
    character_count = superman.history.count()
    creator_count = john_byrne.history.count()

    john_byrne.characters.add(superman)

    assert superman.history.count() == character_count + 1
    assert john_byrne.history.count() == creator_count
    assert [row.creator_id for row in superman.history.first().creators.all()] == [john_byrne.pk]


def test_team_side_add_recorded_on_character(superman, teen_titans):
    count = superman.history.count()

    teen_titans.characters.add(superman)

    assert superman.history.count() == count + 1


def test_role_side_add_recorded_on_credit(credit, writer):
    """Role has no history: this used to raise AttributeError."""
    count = credit.history.count()

    writer.credits_set.add(credit)

    assert credit.history.count() == count + 1
    assert [row.role_id for row in credit.history.first().role.all()] == [writer.pk]


def test_reverse_side_not_recorded_when_history_disabled(settings, basic_issue, wwh_arc):
    settings.SIMPLE_HISTORY_ENABLED = False
    count = basic_issue.history.count()

    wwh_arc.issues.add(basic_issue)

    assert basic_issue.history.count() == count
    assert list(basic_issue.arcs.all()) == [wwh_arc]


def test_arc_link_not_credited_to_next_unrelated_edit(
    auto_login_user, basic_issue, wwh_arc, no_history_merge
):
    """The issue's next save must not show the arc as added in that edit."""
    client, _ = auto_login_user()
    wwh_arc.issues.add(basic_issue)

    basic_issue.title = "Fixed title"
    basic_issue.save()

    resp = client.get(reverse("issue:history", kwargs={"slug": basic_issue.slug}))
    records = [r for r in resp.context["history_list"] if r.delta]
    assert {c.field for c in records[0].delta.changes} == {"title"}
    arc_changes = [c for r in records for c in r.delta.changes if c.field == "arcs"]
    assert len(arc_changes) == 1
    assert str(arc_changes[0].new) == str(wwh_arc)


# Deleting a related object removes its links without an m2m_changed.


def test_arc_delete_recorded_on_issue(basic_issue, wwh_arc, create_user):
    wwh_arc.issues.add(basic_issue)
    count = basic_issue.history.count()
    user = create_user()
    wwh_arc._history_user = user

    wwh_arc.delete()

    assert basic_issue.history.count() == count + 1
    record = basic_issue.history.first()
    assert not record.arcs.exists()
    assert record.history_user == user


def test_unlinked_arc_delete_records_nothing(basic_issue, wwh_arc):
    count = basic_issue.history.count()

    wwh_arc.delete()

    assert basic_issue.history.count() == count


def test_arc_queryset_delete_recorded_on_issue(basic_issue, wwh_arc):
    wwh_arc.issues.add(basic_issue)
    count = basic_issue.history.count()

    type(wwh_arc).objects.filter(pk=wwh_arc.pk).delete()

    assert basic_issue.history.count() == count + 1


def test_creator_delete_recorded_on_character(superman, john_byrne):
    superman.creators.add(john_byrne)
    count = superman.history.count()

    john_byrne.delete()

    assert superman.history.count() == count + 1
    assert not superman.history.first().creators.exists()


def test_universe_delete_recorded_on_every_owner(basic_issue, superman, earth_2_universe):
    basic_issue.universes.add(earth_2_universe)
    superman.universes.add(earth_2_universe)
    issue_count = basic_issue.history.count()
    character_count = superman.history.count()

    earth_2_universe.delete()

    assert basic_issue.history.count() == issue_count + 1
    assert superman.history.count() == character_count + 1


def test_role_delete_recorded_on_credit(credit, writer):
    credit.role.add(writer)
    count = credit.history.count()

    writer.delete()

    assert credit.history.count() == count + 1
    assert not credit.history.first().role.exists()


def test_related_delete_not_recorded_when_history_disabled(settings, basic_issue, wwh_arc):
    wwh_arc.issues.add(basic_issue)
    count = basic_issue.history.count()
    settings.SIMPLE_HISTORY_ENABLED = False

    wwh_arc.delete()

    assert basic_issue.history.count() == count


def test_arc_delete_not_credited_to_next_unrelated_edit(
    auto_login_user, basic_issue, wwh_arc, no_history_merge
):
    client, _ = auto_login_user()
    basic_issue.arcs.add(wwh_arc)
    wwh_arc.delete()

    basic_issue.title = "Fixed title"
    basic_issue.save()

    resp = client.get(reverse("issue:history", kwargs={"slug": basic_issue.slug}))
    records = [r for r in resp.context["history_list"] if r.delta]
    assert {c.field for c in records[0].delta.changes} == {"title"}
    assert any(c.field == "arcs" for c in records[1].delta.changes)

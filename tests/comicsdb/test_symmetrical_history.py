"""History of symmetrical self-referencing M2Ms (Issue.reprints, Series.associated).

Linking A to B also links B to A, so both objects' histories must record it.
"""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from comicsdb.models import Issue, Series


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


def _reprint_ids(record):
    return {row.to_issue_id for row in record.reprints.all()}


def test_reprint_add_recorded_on_both_issues(basic_issue, other_issue):
    a_count = basic_issue.history.count()
    b_count = other_issue.history.count()

    basic_issue.reprints.add(other_issue)

    assert basic_issue.history.count() == a_count + 1
    assert other_issue.history.count() == b_count + 1
    assert _reprint_ids(basic_issue.history.first()) == {other_issue.pk}
    assert _reprint_ids(other_issue.history.first()) == {basic_issue.pk}


def test_reprint_remove_recorded_on_both_issues(basic_issue, other_issue):
    basic_issue.reprints.add(other_issue)
    b_count = other_issue.history.count()

    basic_issue.reprints.remove(other_issue)

    assert other_issue.history.count() == b_count + 1
    assert _reprint_ids(other_issue.history.first()) == set()


def test_reprint_clear_recorded_on_both_issues(basic_issue, other_issue):
    basic_issue.reprints.add(other_issue)
    b_count = other_issue.history.count()

    basic_issue.reprints.clear()

    assert other_issue.history.count() == b_count + 1
    assert _reprint_ids(other_issue.history.first()) == set()


def test_reprint_remove_unlinked_issue_not_recorded(basic_issue, other_issue):
    """Removing an issue that wasn't linked changes nothing on its side."""
    b_count = other_issue.history.count()

    basic_issue.reprints.remove(other_issue)

    assert other_issue.history.count() == b_count


def test_reprint_add_existing_link_not_recorded(basic_issue, other_issue):
    basic_issue.reprints.add(other_issue)
    b_count = other_issue.history.count()

    basic_issue.reprints.add(other_issue)

    assert other_issue.history.count() == b_count


def test_reprint_other_side_gets_same_user_and_reason(basic_issue, other_issue, create_user):
    user = create_user()
    basic_issue._history_user = user
    basic_issue._change_reason = "Linked reprint"

    basic_issue.reprints.add(other_issue)

    record = other_issue.history.first()
    assert record.history_user == user
    assert record.history_change_reason == "Linked reprint"


def test_reprint_other_side_not_recorded_when_history_disabled(settings, basic_issue, other_issue):
    settings.SIMPLE_HISTORY_ENABLED = False
    b_count = other_issue.history.count()

    basic_issue.reprints.add(other_issue)

    assert other_issue.history.count() == b_count
    assert list(other_issue.reprints.all()) == [basic_issue]


def test_reprint_not_credited_to_next_unrelated_edit(
    auto_login_user, basic_issue, other_issue, no_history_merge
):
    """B's next save must not show the reprint as added in that edit (#716)."""
    client, _ = auto_login_user()
    basic_issue.reprints.add(other_issue)

    other_issue.title = "Fixed title"
    other_issue.save()

    resp = client.get(reverse("issue:history", kwargs={"slug": other_issue.slug}))
    records = [r for r in resp.context["history_list"] if r.delta]
    latest_fields = {c.field for c in records[0].delta.changes}
    assert "reprints" not in latest_fields
    assert "title" in latest_fields
    reprint_changes = [c for r in records for c in r.delta.changes if c.field == "reprints"]
    assert len(reprint_changes) == 1
    assert str(reprint_changes[0].new) == str(basic_issue)


def test_associated_add_and_remove_recorded_on_both_series(fc_series, other_series):
    count = other_series.history.count()

    fc_series.associated.add(other_series)

    assert other_series.history.count() == count + 1
    assert {r.to_series_id for r in other_series.history.first().associated.all()} == {fc_series.pk}

    fc_series.associated.remove(other_series)

    assert other_series.history.count() == count + 2
    assert not other_series.history.first().associated.exists()


def test_reprint_self_link_recorded_once(basic_issue):
    count = basic_issue.history.count()

    basic_issue.reprints.add(basic_issue)

    assert basic_issue.history.count() == count + 1


def test_reprint_other_side_gets_same_history_date(basic_issue, other_issue):
    past = timezone.now() - timedelta(days=30)
    basic_issue._history_date = past

    basic_issue.reprints.add(other_issue)

    assert basic_issue.history.latest("history_id").history_date == past
    assert other_issue.history.latest("history_id").history_date == past


def test_reprint_delete_recorded_on_other_issue(basic_issue, other_issue, create_user):
    """Deleting an issue unlinks its reprints without an m2m_changed signal."""
    basic_issue.reprints.add(other_issue)
    b_count = other_issue.history.count()
    user = create_user()
    basic_issue._history_user = user

    basic_issue.delete()

    assert other_issue.history.count() == b_count + 1
    record = other_issue.history.first()
    assert _reprint_ids(record) == set()
    assert record.history_user == user


def test_unlinked_issue_delete_records_nothing_else(basic_issue, other_issue):
    b_count = other_issue.history.count()

    basic_issue.delete()

    assert other_issue.history.count() == b_count


def test_associated_delete_recorded_on_other_series(fc_series, other_series):
    fc_series.associated.add(other_series)
    count = fc_series.history.count()

    other_series.delete()

    assert fc_series.history.count() == count + 1
    record = fc_series.history.first()
    assert record.history_type == "~"
    assert not record.associated.exists()

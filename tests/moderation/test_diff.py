"""What a changeset changed: its net diff and the objects it touches."""

from simple_history.models import HistoricalChanges, HistoricalRecords

from comicsdb import history_diff
from comicsdb.models import Credits, Issue
from moderation import diff
from moderation.models import ChangeSet
from tests.moderation.helpers import changeset_for


def test_net_diff(big_edit, credited_issue, character, writer, artist):
    big_edit(character, writer, artist)
    changeset = changeset_for(credited_issue)

    records, hidden = diff.describe(changeset)
    assert hidden == 0

    root = records[0]
    assert root.display_history_type == "~"
    changes = {change.field: change for change in root.delta.changes}
    assert set(changes) == {"desc", "characters"}
    assert changes["desc"].new == "Wrong description"
    assert changes["characters"].new == "Superman"
    types = sorted(record.display_history_type for record in records[1:])
    assert types == ["+", "-", "~"]


def test_object_changes_batches_its_queries(
    series, character, create_user, website_request, django_assert_max_num_queries
):
    user = create_user()
    del HistoricalRecords.context.request
    for number in range(30):
        Issue.objects.create(
            series=series,
            number=str(number + 10),
            cover_date="2020-01-01",
            edited_by=user,
            created_by=user,
        ).characters.add(character)
    HistoricalRecords.context.request = website_request
    character.delete()
    changeset = ChangeSet.objects.get(content_type__model="character")

    with django_assert_max_num_queries(10):
        objects = diff.object_changes(changeset)

    assert len(objects) == 31


def test_secondary_object_of_the_root_model_is_named(issue, series, website_request):
    user = website_request.user
    del HistoricalRecords.context.request
    other = Issue.objects.create(
        series=series, number="2", cover_date=issue.cover_date, edited_by=user, created_by=user
    )
    HistoricalRecords.context.request = website_request
    issue.reprints.add(other)

    records, _hidden = diff.describe(changeset_for(issue))

    labels = [record.history_target for record in records]
    assert labels[0] == "Issue"
    assert labels[1] == f"Issue: {other}"


def test_secondary_issue_whose_series_is_gone_is_named_by_id(issue, series, website_request):
    user = website_request.user
    del HistoricalRecords.context.request
    other = Issue.objects.create(
        series=series, number="2", cover_date=issue.cover_date, edited_by=user, created_by=user
    )
    HistoricalRecords.context.request = website_request
    issue.reprints.add(other)
    # As if an admin had since deleted the series the reprinted issue was in.
    Issue.history.filter(id=other.pk).update(series_id=999_999)

    records, _hidden = diff.describe(changeset_for(issue))

    assert records[1].history_target == f"Issue: #{other.pk}"


def test_secondary_issues_are_named_with_one_series_query(
    issue, series, create_user, website_request, django_assert_num_queries
):
    user = create_user()
    del HistoricalRecords.context.request
    others = [
        Issue.objects.create(
            series=series,
            number=str(number),
            cover_date=issue.cover_date,
            edited_by=user,
            created_by=user,
        )
        for number in range(2, 7)
    ]
    records = [other.history.get() for other in others]
    HistoricalRecords.context.request = website_request

    with django_assert_num_queries(1):
        names = history_diff.record_names(records)

    assert names == [str(other) for other in others]


def test_a_deleted_creators_credits_are_named_from_history(
    series, create_user, creator, writer, website_request, django_assert_max_num_queries
):
    user = create_user()
    del HistoricalRecords.context.request
    issues = [
        Issue.objects.create(
            series=series,
            number=str(number),
            cover_date="2020-01-01",
            edited_by=user,
            created_by=user,
        )
        for number in range(1, 6)
    ]
    for issue in issues:
        Credits.objects.create(issue=issue, creator=creator).role.add(writer)
    HistoricalRecords.context.request = website_request
    creator.delete()
    changeset = ChangeSet.objects.get(content_type__model="creator")

    with django_assert_max_num_queries(25):
        records, _hidden = diff.describe(changeset)

    labels = [record.history_target for record in records[1:]]
    assert len(labels) == len(issues)
    for issue in issues:
        assert f"Credit: {issue}: {creator.name}" in labels


def test_each_pair_of_records_is_diffed_once(moderation_on, issue, website_request, monkeypatch):
    """``own_fields`` and the net diff compare the same pair here (base to the one
    record): it is diffed once, as each diff reads every M2M snapshot of both records.
    """
    issue.desc = "A wrong description"
    issue.save()
    changeset = changeset_for(issue)
    pairs = []
    diff_against = HistoricalChanges.diff_against

    def counting(record, old_history, *args, **kwargs):
        pairs.append((old_history.history_id, record.history_id))
        return diff_against(record, old_history, *args, **kwargs)

    monkeypatch.setattr(HistoricalChanges, "diff_against", counting)
    (root,) = diff.object_changes(changeset)

    assert set(root.own_fields) == {"desc"}
    assert [change.field for change in root.changes] == ["desc"]
    assert not root.conflicts
    assert len(pairs) == 1

"""What a changeset changed: its net diff and the objects it touches."""

from simple_history.models import HistoricalRecords

from comicsdb.models import Issue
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

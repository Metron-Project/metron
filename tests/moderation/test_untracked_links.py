"""Objects whose first history record was written without their M2M links.

When history tracking was added, ``populate_history`` gave every existing object a first
record with ``bulk_history_create``, which leaves the M2M snapshots empty. The object's
next record then looks as if it added all of its characters, teams, etc., which must not
be taken for part of the change that wrote it.
"""

from importlib import import_module

import pytest
from django.apps import apps
from django.db import connection, transaction
from django.urls import reverse

from comicsdb.models import Character, Issue, Series, Team
from moderation import diff, held
from moderation.models import ChangeSet
from moderation.review import approve, revert_approved, revert_changeset
from tests.moderation.conftest import issue_form_data
from tests.moderation.helpers import changeset_for, held_changeset


def forget_links(obj):
    """Leave ``obj`` with only the kind of history record ``populate_history`` writes."""
    obj.history.all().delete()
    type(obj).history.bulk_history_create([obj])


@pytest.fixture
def team(create_user):
    user = create_user()
    return Team.objects.create(name="Justice League", slug="jl", edited_by=user, created_by=user)


@pytest.fixture
def reprinted(issue, character, team):
    """An issue with a character and a team that its history doesn't know of."""
    issue.characters.add(character)
    issue.teams.add(team)
    forget_links(issue)
    return issue


@pytest.fixture
def trade_paperback(create_user, publisher, trade_paperback_type):
    user = create_user()
    return Series.objects.create(
        name="Final Crisis TPB",
        slug="final-crisis-tpb",
        publisher=publisher,
        volume="1",
        year_began=2009,
        series_type=trade_paperback_type,
        status=Series.Status.COMPLETED,
        edited_by=user,
        created_by=user,
    )


@pytest.fixture
def approved_reprint(t0_client, reprinted, trade_paperback, create_user, reviewer):
    """An approved held create of a trade paperback reprinting ``reprinted``, with a
    character of its own.
    """
    user = create_user()
    batman = Character.objects.create(name="Batman", slug="batman", edited_by=user, created_by=user)
    data = issue_form_data(
        reprinted,
        series=trade_paperback.pk,
        characters=[batman.pk],
        reprints=[reprinted.pk],
    )
    t0_client.post(reverse("issue:create"), data=data)
    changeset = held_changeset()
    approve(changeset, reviewer)
    return changeset


def test_approving_a_reprint_only_links_the_reprinted_issue(
    approved_reprint, reprinted, character, team
):
    collection = Issue.objects.get(pk=approved_reprint.object_id)

    assert list(reprinted.characters.all()) == [character]
    assert list(reprinted.teams.all()) == [team]
    assert list(reprinted.reprints.all()) == [collection]
    [other_side] = [c for c in diff.object_changes(approved_reprint) if c.secondary]
    assert other_side.pk == reprinted.pk
    assert [change.field for change in other_side.changes] == ["reprints"]


def test_reverting_a_reprint_keeps_the_reprinted_issues_links(
    approved_reprint, reprinted, character, team, reviewer
):
    with transaction.atomic():
        revert_approved(approved_reprint, reviewer)

    assert not Issue.objects.filter(pk=approved_reprint.object_id).exists()
    assert list(reprinted.characters.all()) == [character]
    assert list(reprinted.teams.all()) == [team]


def backfill():
    with connection.schema_editor() as schema_editor:
        import_module("comicsdb.migrations.0066_backfill_first_history_links").backfill_links(
            apps, schema_editor
        )


def test_deleting_a_reprinted_issue_only_unlinks_the_other_side(
    issue, reprinted, series, website_request
):
    """The other side of a link a deletion removed is limited to that link too."""
    deleted = Issue.objects.create(
        series=series,
        number="2",
        cover_date=issue.cover_date,
        edited_by=issue.edited_by,
        created_by=issue.created_by,
    )
    deleted.reprints.add(reprinted)
    forget_links(reprinted)
    forget_links(deleted)
    ChangeSet.objects.all().delete()
    # Its history knows the reprint link, so the unlink shows, but not its character.
    backfill()
    reprinted.history.first().characters.all().delete()

    deleted_pk = deleted.pk
    deleted.delete()

    changeset = ChangeSet.objects.get(object_id=deleted_pk)
    [other_side] = [c for c in diff.object_changes(changeset) if c.secondary]
    assert [change.field for change in other_side.changes] == ["reprints"]


def test_backfilled_links_arent_part_of_the_next_edit(
    reprinted, character, team, reviewer, website_request
):
    backfill()
    reprinted.desc = "A new description"
    reprinted.save()
    changeset = changeset_for(reprinted)

    [changes] = diff.object_changes(changeset)
    assert [change.field for change in changes.changes] == ["desc"]
    revert_changeset(changeset, reviewer)
    assert list(reprinted.characters.all()) == [character]
    assert list(reprinted.teams.all()) == [team]


def test_backfill_is_repeatable_and_skips_objects_edited_since(reprinted, character, team):
    backfill()
    backfill()

    first = reprinted.history.get()
    assert [row.character_id for row in first.characters.all()] == [character.pk]
    assert [row.team_id for row in first.teams.all()] == [team.pk]

    forget_links(reprinted)
    reprinted.save()
    backfill()
    assert not reprinted.history.earliest().characters.exists()


def test_backfill_covers_self_links(reprinted, trade_paperback):
    reprinted.series.associated.add(trade_paperback)
    forget_links(trade_paperback)

    backfill()

    [row] = trade_paperback.history.get().associated.all()
    assert (row.from_series_id, row.to_series_id) == (trade_paperback.pk, reprinted.series_id)


def correct():
    with connection.schema_editor() as schema_editor:
        import_module("comicsdb.migrations.0067_correct_latest_history_links").correct_links(
            apps, schema_editor
        )


@pytest.fixture
def linked_from_the_other_side(reprinted, trade_paperback):
    """``reprinted``, edited since its first record, with a reprint link that only the
    collection's history lists.
    """
    collection = Issue.objects.create(
        series=trade_paperback,
        number="1",
        cover_date=reprinted.cover_date,
        edited_by=reprinted.edited_by,
        created_by=reprinted.created_by,
    )
    reprinted.save()
    collection.reprints.add(reprinted)
    reprinted.history.first().reprints.all().delete()
    return collection


def test_corrected_links_arent_part_of_the_next_edit(
    linked_from_the_other_side, reprinted, character, team, reviewer, website_request
):
    correct()
    reprinted.desc = "A new description"
    reprinted.save()
    changeset = changeset_for(reprinted)

    [changes] = diff.object_changes(changeset)
    assert [change.field for change in changes.changes] == ["desc"]
    revert_changeset(changeset, reviewer)
    assert list(reprinted.reprints.all()) == [linked_from_the_other_side]
    assert list(reprinted.characters.all()) == [character]
    assert list(reprinted.teams.all()) == [team]


def test_correction_adds_one_record_that_isnt_an_edit(linked_from_the_other_side, reprinted):
    count = reprinted.history.count()
    edited = held.last_edited(Issue, reprinted.pk)
    before = reprinted.history.first()

    correct()
    correct()

    assert reprinted.history.count() == count + 1
    # So a held change waiting on the issue can still be approved.
    assert held.last_edited(Issue, reprinted.pk) == edited
    added = reprinted.history.first()
    assert added.history_id > before.history_id
    assert added.history_user is None
    assert [c.field for c in added.diff_against(before).changes] == ["reprints"]


def test_correction_drops_links_to_deleted_objects(reprinted, character, team):
    reprinted.save()
    character.skip_history_when_saving = True
    character.delete()
    assert reprinted.history.first().characters.exists()

    correct()

    latest = reprinted.history.first()
    assert not latest.characters.exists()
    assert [row.team_id for row in latest.teams.all()] == [team.pk]


@pytest.fixture
def two_characters(issue, character, create_user):
    user = create_user()
    batman = Character.objects.create(name="Batman", slug="batman", edited_by=user, created_by=user)
    issue.characters.add(character, batman)
    return [character, batman]


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_each_object_deleted_together_can_be_reverted(
    issue, two_characters, website_request, reviewer, order
):
    pks = [character.pk for character in two_characters]
    ChangeSet.objects.all().delete()

    Character.objects.filter(pk__in=pks).delete()

    for index in order:
        changeset = ChangeSet.objects.get(object_id=pks[index])
        [other_side] = [c for c in diff.object_changes(changeset) if c.secondary]
        assert other_side.own_fields == {"characters": {pks[index]}}
        revert_changeset(changeset, reviewer)
        assert issue.characters.filter(pk=pks[index]).exists()
    assert set(issue.characters.values_list("pk", flat=True)) == set(pks)


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_each_collection_deleted_together_can_be_reverted(
    reprinted, trade_paperback, website_request, reviewer, order
):
    pks = []
    for number in ("1", "2"):
        collection = Issue.objects.create(
            series=trade_paperback,
            number=number,
            cover_date=reprinted.cover_date,
            edited_by=reprinted.edited_by,
            created_by=reprinted.created_by,
        )
        collection.reprints.add(reprinted)
        pks.append(collection.pk)
    ChangeSet.objects.all().delete()

    Issue.objects.filter(pk__in=pks).delete()

    assert not reprinted.history.first().reprints.exists()
    for index in order:
        revert_changeset(ChangeSet.objects.get(object_id=pks[index]), reviewer)
        assert reprinted.reprints.filter(pk=pks[index]).exists()
    assert set(reprinted.reprints.values_list("pk", flat=True)) == set(pks)

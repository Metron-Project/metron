"""Approving and reverting live changesets."""

from pathlib import Path

import pytest
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from simple_history.models import HistoricalRecords

from comicsdb.files import avoid_overwrite
from comicsdb.models import Arc, Character, Creator, Credits, Issue, Series
from moderation import conf, diff
from moderation.models import ChangeSet, ScoreEvent, Tier
from moderation.review import ReviewError, approve, revert_changeset
from moderation.scoring import score_changes
from moderation.services import get_profile


def _changeset_for(obj):
    return ChangeSet.objects.get(
        content_type=ContentType.objects.get_for_model(obj), object_id=obj.pk
    )


def _role_ids(credit):
    return set(credit.role.values_list("pk", flat=True))


@pytest.fixture
def contributor(auto_login_user, user_at):
    _client, user = auto_login_user(user_at(Tier.T1))
    return user


@pytest.fixture
def reviewer(user_at):
    return user_at(Tier.T2)


@pytest.fixture
def other_creator(create_user):
    user = create_user()
    return Creator.objects.create(
        name="Walter Simonson", slug="walter-simonson", edited_by=user, created_by=user
    )


@pytest.fixture
def credited_issue(issue, creator, other_creator, writer):
    """``issue`` with two credits, both made before any review began."""
    for credit_creator in (creator, other_creator):
        Credits.objects.create(issue=issue, creator=credit_creator).role.add(writer)
    return issue


@pytest.fixture
def big_edit(moderation_on, contributor, edit_issue, credited_issue, creator, other_creator):
    """The contributor rewrites the issue's description, adds a character, changes one
    credit's roles, deletes the other and adds a third.
    """

    def run(character, writer, artist):
        changed = Credits.objects.get(issue=credited_issue, creator=creator)
        deleted = Credits.objects.get(issue=credited_issue, creator=other_creator)
        new_creator = Creator.objects.create(
            name="New Creator", slug="new-creator", edited_by=contributor, created_by=contributor
        )
        edit_issue(
            credited_issue,
            desc="Wrong description",
            characters=[character.pk],
            **{
                "credits-TOTAL_FORMS": "3",
                "credits-INITIAL_FORMS": "2",
                "credits-0-id": changed.pk,
                "credits-0-issue": credited_issue.pk,
                "credits-0-creator": creator.pk,
                "credits-0-role": [artist.pk],
                "credits-1-id": deleted.pk,
                "credits-1-issue": credited_issue.pk,
                "credits-1-creator": other_creator.pk,
                "credits-1-role": [writer.pk],
                "credits-1-DELETE": "on",
                "credits-2-creator": new_creator.pk,
                "credits-2-role": [writer.pk],
            },
        )
        return changed, deleted, new_creator

    return run


def test_net_diff(big_edit, credited_issue, character, writer, artist):
    big_edit(character, writer, artist)
    changeset = _changeset_for(credited_issue)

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


def test_approve_awards_points(big_edit, credited_issue, character, writer, artist, reviewer):
    big_edit(character, writer, artist)
    changeset = _changeset_for(credited_issue)
    profile = get_profile(changeset.contributor)
    points_before = profile.points

    points = approve(changeset, reviewer, seen_refs=len(changeset.history_refs))

    # Two issue fields (desc, characters) and three credits (added, changed, deleted).
    assert points == 2 + 3
    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.APPROVED
    assert changeset.reviewer == reviewer
    assert changeset.points_awarded == points
    profile.refresh_from_db()
    assert profile.points == points_before + points
    event = ScoreEvent.objects.get(changeset=changeset, reason=ScoreEvent.Reason.APPROVED)
    assert event.points_delta == points


def test_approve_earns_accuracy_bonus(issue, reviewer, website_request):
    contributor = website_request.user
    profile = get_profile(contributor)
    # Still T1 (whose edits are reviewed), one point short of an accuracy bonus.
    profile.points = 1_000 + conf.get("ACCURACY_BONUS_EVERY") - 1
    profile.accuracy = 95
    profile.save()
    issue.title = "Better title"
    issue.save()

    approve(_changeset_for(issue), reviewer)

    profile.refresh_from_db()
    assert profile.accuracy == 96
    assert ScoreEvent.objects.filter(reason=ScoreEvent.Reason.ACCURACY_BONUS).exists()


def test_revert_restores_fields_m2m_and_children(
    big_edit, credited_issue, character, writer, artist, reviewer
):
    changed, deleted, new_creator = big_edit(character, writer, artist)
    changeset = _changeset_for(credited_issue)
    accuracy_before = get_profile(changeset.contributor).accuracy

    warnings = revert_changeset(changeset, reviewer, seen_refs=len(changeset.history_refs))

    assert warnings == []
    issue = Issue.objects.get(pk=credited_issue.pk)
    assert issue.desc == ""
    assert not issue.characters.exists()
    assert issue.edited_by == reviewer
    assert _role_ids(Credits.objects.get(pk=changed.pk)) == {writer.pk}
    recreated = Credits.objects.get(pk=deleted.pk)
    assert _role_ids(recreated) == {writer.pk}
    assert not Credits.objects.filter(issue=issue, creator=new_creator).exists()

    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.REVERTED
    assert changeset.reviewer == reviewer
    assert get_profile(changeset.contributor).accuracy == accuracy_before - conf.get(
        "PENALTY_REJECTED"
    )
    assert ScoreEvent.objects.filter(changeset=changeset, reason=ScoreEvent.Reason.REVERTED)
    record = issue.history.first()
    assert record.history_user == reviewer
    assert record.history_change_reason == f"Reverted in review #{changeset.pk}"
    # The revert itself isn't queued for review.
    assert not ChangeSet.objects.filter(status=ChangeSet.Status.PENDING).exists()


def test_revert_deletes_created_objects(series, creator, reviewer, website_request):
    contributor = website_request.user
    issue = Issue.objects.create(
        series=series,
        number="99",
        cover_date="2020-01-01",
        edited_by=contributor,
        created_by=contributor,
    )
    Credits.objects.create(issue=issue, creator=creator)
    changeset = _changeset_for(issue)
    # Series, number and cover date (the rest are left empty or at their defaults), and
    # the credit.
    assert score_changes(changeset) == 3 + 1

    revert_changeset(changeset, reviewer)

    assert not Issue.objects.filter(pk=issue.pk).exists()
    assert not Credits.objects.filter(issue_id=issue.pk).exists()
    deletion = Issue.history.filter(id=issue.pk, history_type="-").get()
    assert deletion.history_user == reviewer
    assert deletion.history_change_reason == f"Reverted in review #{changeset.pk}"


def test_revert_refused_on_conflict(issue, reviewer, create_user, website_request):
    issue.title = "Contributor's title"
    issue.save()
    changeset = _changeset_for(issue)
    # Someone else changes the same field afterwards.
    issue._history_user = create_user(is_superuser=True)
    issue.title = "Someone else's title"
    issue.save()

    with pytest.raises(ReviewError, match="same fields"):
        revert_changeset(changeset, reviewer)

    issue.refresh_from_db()
    assert issue.title == "Someone else's title"
    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.PENDING
    assert not ScoreEvent.objects.exists()


def test_revert_keeps_later_edits_to_other_fields(issue, reviewer, create_user, website_request):
    issue.title = "Contributor's title"
    issue.save()
    changeset = _changeset_for(issue)
    issue._history_user = create_user(is_superuser=True)
    issue.desc = "Someone else's description"
    issue.save()

    revert_changeset(changeset, reviewer)

    issue.refresh_from_db()
    assert issue.title == ""
    assert issue.desc == "Someone else's description"


def test_decision_refused_when_changeset_grew(issue, reviewer, website_request):
    issue.title = "One"
    issue.save()
    changeset = _changeset_for(issue)
    seen = len(changeset.history_refs)
    issue.title = "Two"
    issue.save()

    with pytest.raises(ReviewError, match="more changes"):
        approve(changeset, reviewer, seen_refs=seen)


def test_cannot_review_own_changes(issue, website_request):
    issue.title = "Mine"
    issue.save()
    changeset = _changeset_for(issue)

    with pytest.raises(ReviewError):
        approve(changeset, website_request.user)


def test_cannot_review_twice(issue, reviewer, website_request):
    issue.title = "Once"
    issue.save()
    changeset = _changeset_for(issue)
    approve(changeset, reviewer)

    with pytest.raises(ReviewError, match="already"):
        revert_changeset(changeset, reviewer)


def test_approving_no_net_change_records_nothing(issue, reviewer, website_request):
    original = issue.desc
    issue.desc = "Changed"
    issue.save()
    issue.desc = original
    issue.save()
    changeset = _changeset_for(issue)

    assert approve(changeset, reviewer) == 0
    assert not ScoreEvent.objects.exists()
    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.APPROVED


def test_revert_restores_a_deleted_characters_links(character, issue, reviewer, website_request):
    website_request_user = website_request.user
    del HistoricalRecords.context.request  # Linking it isn't part of the change.
    issue.characters.add(character)
    HistoricalRecords.context.request = website_request
    character._history_user = website_request_user
    character_pk = character.pk

    character.delete()
    changeset = ChangeSet.objects.get(object_id=character_pk, content_type__model="character")

    revert_changeset(changeset, reviewer)

    restored = Character.objects.get(pk=character_pk)
    assert list(issue.characters.all()) == [restored]


def test_revert_recreates_a_deleted_creators_credits(
    issue, creator, writer, reviewer, website_request
):
    credit = Credits.objects.create(issue=issue, creator=creator)
    credit.role.add(writer)
    ChangeSet.objects.all().delete()
    creator_pk, credit_pk = creator.pk, credit.pk

    creator.delete()
    changeset = ChangeSet.objects.get()

    warnings = revert_changeset(changeset, reviewer)

    assert warnings == []  # Creators have nothing without history to lose.
    restored = Credits.objects.get(pk=credit_pk)
    assert restored.creator_id == creator_pk
    assert _role_ids(restored) == {writer.pk}


def test_own_reprint_link_elsewhere_does_not_block_revert(issue, series, reviewer, website_request):
    user = website_request.user
    other = Issue.objects.create(
        series=series, number="2", cover_date=issue.cover_date, edited_by=user, created_by=user
    )
    ChangeSet.objects.all().delete()
    issue.desc = "Contributor's description"
    issue.save()
    issue_changeset = _changeset_for(issue)
    # The contributor then links the other issue to this one, from the other issue.
    other.reprints.add(issue)

    revert_changeset(issue_changeset, reviewer)

    issue.refresh_from_db()
    assert issue.desc == ""
    assert list(issue.reprints.all()) == [other]


def test_revert_refused_when_deleting_would_remove_others_records(
    series, creator, reviewer, create_user, website_request
):
    user = website_request.user
    created = Issue.objects.create(
        series=series, number="7", cover_date="2020-01-01", edited_by=user, created_by=user
    )
    changeset = _changeset_for(created)
    # A trusted editor adds a credit to the new issue (not part of the changeset).
    del HistoricalRecords.context.request
    Credits.objects.create(issue=created, creator=creator)
    HistoricalRecords.context.request = website_request

    with pytest.raises(ReviewError, match="would also delete"):
        revert_changeset(changeset, reviewer)

    assert Issue.objects.filter(pk=created.pk).exists()


def test_revert_of_a_deleted_issue_warns_about_untracked_records(issue, reviewer, website_request):
    issue_pk = issue.pk
    issue.delete()
    changeset = _changeset_for(Issue(pk=issue_pk))

    warnings = revert_changeset(changeset, reviewer)

    assert Issue.objects.filter(pk=issue_pk).exists()
    assert len(warnings) == 1
    assert "collection items" in warnings[0]
    assert "reading list items" in warnings[0]


def test_edits_saved_in_between_are_not_the_contributors(issue, reviewer, user_at, website_request):
    contributor = website_request.user
    issue.title = "Contributor's title"
    issue.save()
    # Another T1 user changes the description between the contributor's saves...
    website_request.user = user_at(Tier.T1)
    issue.desc = "Someone else's description"
    issue.save()
    # ...and the contributor's next save carries it over unchanged.
    website_request.user = contributor
    issue.save()
    changeset = ChangeSet.objects.get(object_id=issue.pk, contributor=contributor)

    root = diff.object_changes(changeset)[0]
    assert [change.field for change in root.changes] == ["title"]
    assert not root.conflicted
    assert score_changes(changeset) == 1

    revert_changeset(changeset, reviewer)

    issue.refresh_from_db()
    assert issue.title == ""
    assert issue.desc == "Someone else's description"


def test_revert_refused_when_deleting_would_remove_others_links(issue, reviewer, website_request):
    created = Character.objects.create(
        name="New", slug="new", edited_by=website_request.user, created_by=website_request.user
    )
    changeset = _changeset_for(created)
    # A trusted editor links an issue to it, which records history on the issue only.
    del HistoricalRecords.context.request
    issue.characters.add(created)
    HistoricalRecords.context.request = website_request

    with pytest.raises(ReviewError, match="links from issues"):
        revert_changeset(changeset, reviewer)

    assert list(issue.characters.all()) == [created]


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


def test_revert_refused_when_a_restored_reference_is_gone(
    issue, series, publisher, single_issue_type, reviewer, create_user, website_request
):
    user = create_user()
    del HistoricalRecords.context.request
    new_series = Series.objects.create(
        name="New Series",
        slug="new-series",
        publisher=publisher,
        volume="1",
        year_began=2010,
        series_type=single_issue_type,
        status=Series.Status.COMPLETED,
        edited_by=user,
        created_by=user,
    )
    HistoricalRecords.context.request = website_request
    issue.series = new_series
    issue.save()
    changeset = _changeset_for(issue)
    # An admin then deletes the issue's old series, now empty.
    del HistoricalRecords.context.request
    series.delete()
    HistoricalRecords.context.request = website_request

    with pytest.raises(ReviewError, match="clash"):
        revert_changeset(changeset, reviewer)

    issue.refresh_from_db()
    assert issue.series == new_series
    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.PENDING


def _gif(name):
    return SimpleUploadedFile(name, b"not really a gif", content_type="image/gif")


@pytest.fixture
def arc_with_image(settings, tmp_path, create_user):
    settings.MEDIA_ROOT = str(tmp_path)
    user = create_user()
    return Arc.objects.create(
        name="Final Crisis",
        slug="final-crisis",
        image=_gif("good.gif"),
        edited_by=user,
        created_by=user,
    )


def _replace_image(arc, callbacks_capture):
    with callbacks_capture(execute=True):
        arc.image = _gif("wrong.gif")
        arc.save()
    return _changeset_for(arc)


def test_revert_restores_a_replaced_image(
    arc_with_image, reviewer, django_capture_on_commit_callbacks, website_request
):
    arc = arc_with_image
    good = arc.image.name
    changeset = _replace_image(arc, django_capture_on_commit_callbacks)
    wrong = Arc.objects.get(pk=arc.pk).image.name
    # Kept while the change waits for review.
    assert arc.image.storage.exists(good)

    with django_capture_on_commit_callbacks(execute=True):
        warnings = revert_changeset(changeset, reviewer)

    assert warnings == []
    arc.refresh_from_db()
    assert arc.image.name == good
    assert arc.image.storage.exists(good)
    assert not arc.image.storage.exists(wrong)


def test_approve_deletes_the_replaced_image(
    arc_with_image, reviewer, django_capture_on_commit_callbacks, website_request
):
    arc = arc_with_image
    good = arc.image.name
    changeset = _replace_image(arc, django_capture_on_commit_callbacks)

    with django_capture_on_commit_callbacks(execute=True):
        approve(changeset, reviewer)

    arc.refresh_from_db()
    assert arc.image.storage.exists(arc.image.name)
    assert not arc.image.storage.exists(good)


def test_recreated_without_a_missing_image_says_so(
    arc_with_image, reviewer, django_capture_on_commit_callbacks, website_request
):
    arc = arc_with_image
    arc_pk, storage, name = arc.pk, arc.image.storage, arc.image.name
    arc.delete()
    changeset = ChangeSet.objects.get(object_id=arc_pk, content_type__model="arc")
    storage.delete(name)  # Gone, as if deleted before files were kept for reverts.

    warnings = revert_changeset(changeset, reviewer)

    assert Arc.objects.get(pk=arc_pk).image.name == ""
    assert any("recreated without its" in warning for warning in warnings)


def test_revert_restores_a_replaced_character_image(
    settings, tmp_path, reviewer, django_capture_on_commit_callbacks, website_request
):
    settings.MEDIA_ROOT = str(tmp_path)
    user = website_request.user
    del HistoricalRecords.context.request
    character = Character.objects.create(
        name="Superman",
        slug="superman-2",
        image=_gif("good.gif"),
        edited_by=user,
        created_by=user,
    )
    HistoricalRecords.context.request = website_request
    good = character.image.name
    with django_capture_on_commit_callbacks(execute=True):
        character.image = _gif("wrong.gif")
        character.save()
    assert character.image.storage.exists(good)

    revert_changeset(_changeset_for(character), reviewer)

    character.refresh_from_db()
    assert character.image.name == good


def test_deciding_one_changeset_keeps_files_another_needs(
    arc_with_image, reviewer, user_at, django_capture_on_commit_callbacks, website_request
):
    arc = arc_with_image
    storage = arc.image.storage
    first = arc.image.name
    contributor_a = website_request.user
    with django_capture_on_commit_callbacks(execute=True):
        arc.image = _gif("second.gif")
        arc.save()
    second = Arc.objects.get(pk=arc.pk).image.name
    website_request.user = user_at(Tier.T1)  # Contributor B.
    with django_capture_on_commit_callbacks(execute=True):
        arc.image = _gif("third.gif")
        arc.save()
    changeset_a = ChangeSet.objects.get(object_id=arc.pk, contributor=contributor_a)
    changeset_b = ChangeSet.objects.get(object_id=arc.pk, contributor=website_request.user)

    with django_capture_on_commit_callbacks(execute=True):
        approve(changeset_a, reviewer)

    # A replaced the first image; B's revert still needs the second.
    assert not storage.exists(first)
    assert storage.exists(second)

    with django_capture_on_commit_callbacks(execute=True):
        revert_changeset(changeset_b, reviewer)

    arc.refresh_from_db()
    assert arc.image.name == second


def test_review_locks_only_the_changeset_row(issue, reviewer, website_request):
    issue.title = "Locked"
    issue.save()
    changeset = _changeset_for(issue)

    with CaptureQueriesContext(connection) as queries:
        approve(changeset, reviewer)

    locks = [
        q["sql"] for q in queries if "moderation_changeset" in q["sql"] and "FOR UPDATE" in q["sql"]
    ]
    assert locks
    assert all('FOR UPDATE OF "moderation_changeset"' in sql for sql in locks)


def test_approving_a_large_changeset_stays_cheap(
    series, character, create_user, reviewer, website_request, django_assert_max_num_queries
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

    with django_assert_max_num_queries(25):
        approve(changeset, reviewer)


def test_a_reviewed_upload_does_not_overwrite_a_file_in_use(arc_with_image, website_request):
    arc = arc_with_image
    taken = Arc.objects.get(pk=arc.pk).image.name
    arc.image = _gif(Path(taken).name)  # The same name, the same day.

    avoid_overwrite(arc)

    assert arc.image.name != Path(taken).name
    assert arc.image.name.endswith(".gif")


def test_a_trusted_upload_keeps_its_name(arc_with_image):
    arc = arc_with_image
    name = Path(Arc.objects.get(pk=arc.pk).image.name).name
    arc.image = _gif(name)

    avoid_overwrite(arc)

    assert arc.image.name == name


def test_cleanup_keeps_a_file_another_object_uses(
    arc_with_image, reviewer, create_user, django_capture_on_commit_callbacks, website_request
):
    arc = arc_with_image
    shared = arc.image.name
    user = create_user()
    del HistoricalRecords.context.request
    other = Arc.objects.create(name="Other", slug="other", edited_by=user, created_by=user)
    Arc.objects.filter(pk=other.pk).update(image=shared)
    HistoricalRecords.context.request = website_request
    changeset = _replace_image(arc, django_capture_on_commit_callbacks)

    with django_capture_on_commit_callbacks(execute=True):
        approve(changeset, reviewer)

    assert arc.image.storage.exists(shared)


def test_secondary_object_of_the_root_model_is_named(issue, series, website_request):
    user = website_request.user
    del HistoricalRecords.context.request
    other = Issue.objects.create(
        series=series, number="2", cover_date=issue.cover_date, edited_by=user, created_by=user
    )
    HistoricalRecords.context.request = website_request
    issue.reprints.add(other)

    records, _hidden = diff.describe(_changeset_for(issue))

    labels = [record.history_target for record in records]
    assert labels[0] == "Issue"
    assert labels[1] == f"Issue: {other}"

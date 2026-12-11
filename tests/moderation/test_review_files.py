"""The image files a changeset replaces, deletes or uploads, and what a decision does with them."""

from pathlib import Path

from simple_history.models import HistoricalRecords

from comicsdb.files import avoid_overwrite
from comicsdb.models import Arc, Character, Issue
from moderation import files, held
from moderation.models import ChangeSet, Tier
from moderation.review import approve, revert_changeset
from tests.moderation.helpers import changeset_for, gif, replace_image


def test_revert_restores_a_replaced_image(
    arc_with_image, reviewer, django_capture_on_commit_callbacks, website_request
):
    arc = arc_with_image
    good = arc.image.name
    changeset = replace_image(arc, django_capture_on_commit_callbacks)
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
    changeset = replace_image(arc, django_capture_on_commit_callbacks)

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
        image=gif("good.gif"),
        edited_by=user,
        created_by=user,
    )
    HistoricalRecords.context.request = website_request
    good = character.image.name
    with django_capture_on_commit_callbacks(execute=True):
        character.image = gif("wrong.gif")
        character.save()
    assert character.image.storage.exists(good)

    revert_changeset(changeset_for(character), reviewer)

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
        arc.image = gif("second.gif")
        arc.save()
    second = Arc.objects.get(pk=arc.pk).image.name
    website_request.user = user_at(Tier.T1)  # Contributor B.
    with django_capture_on_commit_callbacks(execute=True):
        arc.image = gif("third.gif")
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


def test_a_reviewed_upload_does_not_overwrite_a_file_in_use(arc_with_image, website_request):
    arc = arc_with_image
    taken = Arc.objects.get(pk=arc.pk).image.name
    arc.image = gif(Path(taken).name)  # The same name, the same day.

    avoid_overwrite(arc)

    assert arc.image.name != Path(taken).name
    assert arc.image.name.endswith(".gif")


def test_a_trusted_upload_does_not_overwrite_a_file_in_use(arc_with_image):
    """No review is pending for this edit, but the file there may be kept for another
    changeset's revert, or be another object's."""
    arc = arc_with_image
    taken = Arc.objects.get(pk=arc.pk).image.name
    arc.image = gif(Path(taken).name)

    avoid_overwrite(arc)

    assert arc.image.name != Path(taken).name
    assert arc.image.name.endswith(".gif")


def test_an_upload_to_a_free_name_keeps_it(arc_with_image):
    arc = arc_with_image
    arc.image = gif("free.gif")

    avoid_overwrite(arc)

    assert arc.image.name == "free.gif"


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
    changeset = replace_image(arc, django_capture_on_commit_callbacks)

    with django_capture_on_commit_callbacks(execute=True):
        approve(changeset, reviewer)

    assert arc.image.storage.exists(shared)


def test_a_cascaded_deletes_images_are_kept_for_the_origins_review(
    settings,
    tmp_path,
    series,
    issue,
    user_at,
    django_capture_on_commit_callbacks,
    website_request,
):
    """Series edits are reviewed even when the editor's issue edits aren't (T2)."""
    settings.MEDIA_ROOT = str(tmp_path)
    issue.image = gif("cover.gif")
    issue.save()
    cover = issue.image.name
    ChangeSet.objects.all().delete()
    website_request.user = user_at(Tier.T2)

    with django_capture_on_commit_callbacks(execute=True):
        series.delete()

    assert issue.image.storage.exists(cover)
    changeset = ChangeSet.objects.get()
    warnings = revert_changeset(changeset, user_at(Tier.T3))
    assert Issue.objects.get(pk=issue.pk).image.name == cover
    assert not any("Cover" in warning for warning in warnings)


def test_deleting_files_that_are_already_gone_is_no_error(media, db):
    """The deletions don't check ``exists()`` first, which costs S3 a request each."""
    files._delete(Arc._meta.get_field("image"), "arc/2020/01/01/gone.jpg")
    held._delete_paths([f"{held.PENDING_DIR}/1/image/gone.jpg"])
    held.delete_saved_files([(held.pending_storage(), "gone.jpg")])

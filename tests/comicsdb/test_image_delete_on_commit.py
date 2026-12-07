"""Replaced and deleted images are removed only once the transaction commits."""

from unittest.mock import patch

import pytest
from django.contrib import admin
from django.core.files.uploadedfile import SimpleUploadedFile

from comicsdb.admin.issue import IssueAdmin
from comicsdb.files import delete_file_on_commit
from comicsdb.models import Imprint, Issue, Publisher, Series, Universe
from comicsdb.models.arc import Arc
from comicsdb.models.series import SeriesType


@pytest.fixture
def media_root(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


def _image(name):
    return SimpleUploadedFile(name, b"not really a gif", content_type="image/gif")


@pytest.fixture
def arc(media_root, create_user):
    user = create_user()
    return Arc.objects.create(
        name="Final Crisis",
        slug="final-crisis",
        image=_image("old.gif"),
        edited_by=user,
        created_by=user,
    )


def test_replaced_image_deleted_on_commit(arc, django_capture_on_commit_callbacks):
    old = arc.image.path

    with django_capture_on_commit_callbacks() as callbacks:
        arc.image = _image("new.gif")
        arc.save()
        # Not yet: a rollback would leave the row pointing at the old file.
        assert arc.image.storage.exists(old)

    assert len(callbacks) == 1
    for callback in callbacks:
        callback()
    assert not arc.image.storage.exists(old)


def _run_at_once(func, robust=False):
    """``transaction.on_commit`` outside a transaction: the callback runs at once."""
    func()


def test_replaced_image_deleted_outside_a_transaction(arc):
    """E.g. an admin action or an API update, which run in autocommit."""
    old = arc.image.name

    with patch("django.db.transaction.on_commit", _run_at_once):
        arc.image = _image("new.gif")
        arc.save()

    assert not arc.image.storage.exists(old)
    assert arc.image.storage.exists(arc.image.name)


def test_deleted_objects_image_deleted_on_commit(arc, django_capture_on_commit_callbacks):
    path = arc.image.path
    storage = arc.image.storage

    with django_capture_on_commit_callbacks(execute=True):
        arc.delete()
        assert storage.exists(path)

    assert not storage.exists(path)


def test_upload_stored_over_the_old_file_is_kept(arc, django_capture_on_commit_callbacks):
    """Media storage overwrites: a new upload saved under the old file's name must not be
    deleted as the replaced file."""
    old = Arc.objects.get(pk=arc.pk).image
    # As after saving an upload that the storage wrote to the same name.
    arc.image.name = old.name

    with django_capture_on_commit_callbacks(execute=True):
        delete_file_on_commit(old, arc)

    assert old.storage.exists(old.name)


@pytest.fixture
def other_arc_sharing_the_image(arc, create_user):
    """Another arc using ``arc``'s file, as when an upload was stored over it."""
    user = create_user()
    other = Arc.objects.create(name="Other", slug="other", edited_by=user, created_by=user)
    Arc.objects.filter(pk=other.pk).update(image=arc.image.name)
    return other


@pytest.mark.usefixtures("other_arc_sharing_the_image")
def test_replaced_image_another_object_uses_is_kept(arc, django_capture_on_commit_callbacks):
    old = arc.image.name

    with django_capture_on_commit_callbacks(execute=True):
        arc.image = _image("new.gif")
        arc.save()

    assert arc.image.storage.exists(old)


@pytest.mark.usefixtures("other_arc_sharing_the_image")
def test_deleted_objects_image_another_object_uses_is_kept(arc, django_capture_on_commit_callbacks):
    name, storage = arc.image.name, arc.image.storage

    with django_capture_on_commit_callbacks(execute=True):
        arc.delete()

    assert storage.exists(name)


@pytest.mark.parametrize("model_name", ["Imprint", "Universe"])
def test_imprint_and_universe_images_deleted_with_them(
    media_root, create_user, model_name, django_capture_on_commit_callbacks
):
    user = create_user()
    publisher = Publisher.objects.create(
        name="DC Comics", slug="dc-comics", edited_by=user, created_by=user
    )
    model = Imprint if model_name == "Imprint" else Universe
    obj = model.objects.create(
        name="Vertigo",
        slug="vertigo",
        publisher=publisher,
        image=_image("logo.gif"),
        edited_by=user,
        created_by=user,
    )
    storage, path = obj.image.storage, obj.image.name

    with django_capture_on_commit_callbacks(execute=True):
        obj.delete()

    assert not storage.exists(path)


def test_remove_cover_admin_action_deletes_on_commit(
    media_root, create_user, rf, django_capture_on_commit_callbacks
):
    user = create_user(is_superuser=True, is_staff=True)
    publisher = Publisher.objects.create(
        name="DC Comics", slug="dc-comics", edited_by=user, created_by=user
    )
    series = Series.objects.create(
        name="Final Crisis",
        slug="final-crisis",
        publisher=publisher,
        volume="1",
        year_began=2008,
        series_type=SeriesType.objects.get(name="Single Issue"),
        status=Series.Status.COMPLETED,
        edited_by=user,
        created_by=user,
    )
    issue = Issue.objects.create(
        series=series,
        number="1",
        cover_date="2008-07-01",
        image=_image("cover.gif"),
        edited_by=user,
        created_by=user,
    )
    storage, path = issue.image.storage, issue.image.name
    request = rf.post("/")
    request.user = user
    model_admin = IssueAdmin(Issue, admin.site)
    model_admin.message_user = lambda *args, **kwargs: None

    with django_capture_on_commit_callbacks() as callbacks:
        model_admin.remove_cover(request, Issue.objects.filter(pk=issue.pk))
        assert storage.exists(path)  # Not before the change commits.

    for callback in callbacks:
        callback()
    issue.refresh_from_db()
    assert not issue.image
    assert not storage.exists(path)


def test_replaced_image_thumbnails_deleted_too(arc, django_capture_on_commit_callbacks):
    old = Arc.objects.get(pk=arc.pk).image
    with (
        patch("comicsdb.files.delete_image") as delete_image,
        django_capture_on_commit_callbacks(execute=True),
    ):
        arc.image = _image("new.gif")
        arc.save()

    # sorl's delete removes the file and its thumbnails.
    delete_image.assert_called_once()
    assert delete_image.call_args.args[0].name == old.name


def test_a_failed_file_delete_does_not_fail_the_request(
    arc, django_capture_on_commit_callbacks, caplog
):
    with (
        patch("comicsdb.files.delete_image", side_effect=OSError("S3 timeout")),
        django_capture_on_commit_callbacks(execute=True),
    ):
        arc.image = _image("new.gif")
        arc.save()

    arc.refresh_from_db()
    assert arc.image.name.endswith("new.gif")
    assert "S3 timeout" in caplog.text

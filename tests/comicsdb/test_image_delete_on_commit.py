"""Replaced and deleted images are removed only once the transaction commits."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from comicsdb.files import delete_file_on_commit
from comicsdb.models.arc import Arc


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

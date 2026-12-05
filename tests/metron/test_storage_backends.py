"""Tests for metron.storage_backends.UniqueUploadTo."""

from datetime import datetime

from metron.storage_backends import UniqueUploadTo


def test_same_filename_gets_unique_names():
    upload_to = UniqueUploadTo("issue/%Y/%m/%d/")

    first = upload_to(None, "c1.JPG")
    second = upload_to(None, "c1.JPG")

    assert first != second
    assert first.startswith(datetime.now().strftime("issue/%Y/%m/%d/"))
    assert first.endswith(".jpg")


def test_equal_paths_compare_equal():
    # Without this makemigrations would see a changed field every run.
    assert UniqueUploadTo("issue/") == UniqueUploadTo("issue/")
    assert UniqueUploadTo("issue/") != UniqueUploadTo("team/")

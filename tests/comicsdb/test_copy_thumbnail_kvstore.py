"""Copying sorl-thumbnail's records from its old Redis store to the database."""

from fnmatch import fnmatch
from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from sorl.thumbnail.models import KVStore

IMAGE_KEY = "sorl-thumbnail||image||abc"
THUMBNAILS_KEY = "sorl-thumbnail||thumbnails||abc"


class FakeRedis:
    """The few Redis calls the command makes, over a dict of str keys and values."""

    def __init__(self, data):
        self.data = {key.encode(): value.encode() for key, value in data.items()}

    def scan_iter(self, match, count):
        return [key for key in self.data if fnmatch(key.decode(), match)]

    def mget(self, keys):
        return [self.data.get(key) for key in keys]


def _copy(data, *args):
    out = StringIO()
    with patch("redis.from_url", return_value=FakeRedis(data)) as from_url:
        call_command("copy_thumbnail_kvstore", *args, stdout=out)
    return from_url, out.getvalue()


@pytest.mark.django_db
def test_copies_sorl_records_only():
    data = {
        IMAGE_KEY: '{"name": "issue/cover.jpg", "size": [600, 900]}',
        THUMBNAILS_KEY: '["abc-thumb"]',
        ":1:select2-something": "not sorl's",
    }

    _from_url, out = _copy(data, "--batch-size", "1")

    assert dict(KVStore.objects.values_list("key", "value")) == {
        IMAGE_KEY: data[IMAGE_KEY],
        THUMBNAILS_KEY: data[THUMBNAILS_KEY],
    }
    assert "Copied 2 records" in out


@pytest.mark.django_db
def test_keeps_records_the_database_store_wrote_since():
    KVStore.objects.create(key=IMAGE_KEY, value="newer")

    _copy({IMAGE_KEY: "older"})

    assert KVStore.objects.get(key=IMAGE_KEY).value == "newer"


@pytest.mark.django_db
def test_dry_run_copies_nothing():
    _from_url, out = _copy({IMAGE_KEY: "{}"}, "--dry-run")

    assert not KVStore.objects.exists()
    assert "Found 1 records" in out


@pytest.mark.django_db
def test_reads_the_old_stores_redis_by_default(monkeypatch):
    monkeypatch.setenv("THUMBNAIL_REDIS_HOST", "redis.internal")

    from_url, _out = _copy({})

    from_url.assert_called_once_with("redis://redis.internal:6379/0")

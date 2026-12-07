"""Copying sorl-thumbnail's records from its old Redis store to the database."""

import json
from fnmatch import fnmatch
from io import StringIO
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.core.management import CommandError, call_command
from sorl.thumbnail.models import KVStore

IMAGE_KEY = "sorl-thumbnail||image||abc"
THUMBNAILS_KEY = "sorl-thumbnail||thumbnails||abc"

pytestmark = pytest.mark.django_db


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


def _stored():
    return dict(KVStore.objects.values_list("key", "value"))


def test_copies_sorl_records_only():
    data = {
        IMAGE_KEY: '{"name": "issue/cover.jpg", "size": [600, 900]}',
        THUMBNAILS_KEY: '["t1"]',
        ":1:select2-something": "not sorl's",
    }

    _from_url, out = _copy(data, "--batch-size", "1")

    assert _stored() == {IMAGE_KEY: data[IMAGE_KEY], THUMBNAILS_KEY: data[THUMBNAILS_KEY]}
    assert "added 2" in out


def test_keeps_an_image_record_the_database_store_wrote_since():
    KVStore.objects.create(key=IMAGE_KEY, value="newer")

    _from_url, out = _copy({IMAGE_KEY: "older"})

    assert _stored() == {IMAGE_KEY: "newer"}
    assert "added 0, merged 0" in out


def test_merges_thumbnail_lists():
    """So the thumbnails made before the switch are still deleted with their image."""
    KVStore.objects.create(key=THUMBNAILS_KEY, value='["new"]')

    _from_url, out = _copy({THUMBNAILS_KEY: '["t1", "new", "t2"]'})

    assert json.loads(_stored()[THUMBNAILS_KEY]) == ["new", "t1", "t2"]
    assert "merged 1" in out


def test_drops_cached_misses_for_what_it_copies():
    cache.set(IMAGE_KEY, "a cached miss")

    _copy({IMAGE_KEY: "{}"})

    assert cache.get(IMAGE_KEY) is None


def test_dry_run_copies_nothing():
    _from_url, out = _copy({IMAGE_KEY: "{}"}, "--dry-run")

    assert not KVStore.objects.exists()
    assert "Found 1 records" in out


def test_warns_when_it_finds_nothing():
    _from_url, out = _copy({})

    assert "Found no records" in out


def _settings(values):
    """Stand in for decouple's ``config``, which also reads the developer's .env file."""

    def config(name, default=None):
        return values.get(name, default)

    return patch("comicsdb.management.commands.copy_thumbnail_kvstore.config", config)


def test_reads_the_old_stores_redis_by_default():
    with _settings({"THUMBNAIL_REDIS_HOST": "redis.internal", "REDIS_URL": "redis://x/1"}):
        from_url, _out = _copy({})

    from_url.assert_called_once_with("redis://redis.internal:6379/0")


def test_reads_redis_url_without_the_old_variable():
    url = "rediss://user:secret@redis.example:25061/0"

    with _settings({"REDIS_URL": url}):
        from_url, out = _copy({})

    from_url.assert_called_once_with(url)
    assert "secret" not in out


def test_batch_size_must_be_positive():
    with pytest.raises(CommandError, match="at least 1"):
        _copy({}, "--batch-size", "0")

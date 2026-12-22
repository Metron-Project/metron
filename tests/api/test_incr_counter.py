import uuid
from unittest.mock import patch

import pytest
from django.core.cache.backends.locmem import LocMemCache

from api.cache import incr_counter


@pytest.fixture
def local_cache():
    return LocMemCache(f"test-incr-counter-{uuid.uuid4()}", {})


def test_creates_missing_counter_at_one(local_cache):
    assert incr_counter(local_cache, "key", timeout=60) == 1
    assert local_cache.get("key") == 1


def test_increments_existing_counter(local_cache):
    incr_counter(local_cache, "key", timeout=60)
    assert incr_counter(local_cache, "key", timeout=60) == 2


def test_existing_counter_skips_add(local_cache):
    local_cache.set("key", 5)
    with patch.object(local_cache, "add") as add:
        assert incr_counter(local_cache, "key", timeout=60) == 6
    add.assert_not_called()


def test_lost_creation_race_still_counts(local_cache):
    """If another caller creates the counter between our incr() and add(), the
    increment goes onto theirs instead of being lost."""
    real_add = local_cache.add

    def add_after_rival(key, value, timeout):
        real_add(key, 1, timeout=timeout)  # the rival's add wins
        return real_add(key, value, timeout=timeout)

    with patch.object(local_cache, "add", side_effect=add_after_rival):
        assert incr_counter(local_cache, "key", timeout=60) == 2


def test_new_counter_gets_timeout(local_cache):
    with patch.object(local_cache, "add", wraps=local_cache.add) as add:
        incr_counter(local_cache, "key", timeout=123)
    add.assert_called_once_with("key", 1, timeout=123)

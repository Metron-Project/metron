import uuid
from unittest.mock import MagicMock, call, patch

import pytest
from django.core.cache.backends.locmem import LocMemCache

from metron.cache_backends import incr_counter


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


def test_increment_keeps_the_first_timeout(local_cache):
    """The window starts at the first increment: later ones don't extend it."""
    incr_counter(local_cache, "key", timeout=60)
    expiry = local_cache._expire_info[local_cache.make_key("key")]
    incr_counter(local_cache, "key", timeout=60)
    assert local_cache._expire_info[local_cache.make_key("key")] == expiry


def test_counter_expiring_after_lost_race_starts_fresh():
    """If the rival's counter expires between our failed add() and the second
    incr(), a fresh counter is started rather than raising."""
    backend = MagicMock()
    backend.incr.side_effect = [ValueError, ValueError]  # missing, then expired
    backend.add.side_effect = [False, True]  # the rival wins, then ours starts fresh
    assert incr_counter(backend, "key", timeout=60) == 1
    assert backend.add.call_args_list == [call("key", 1, timeout=60)] * 2

"""Copy sorl-thumbnail's records from its old Redis key-value store to the database.

sorl-thumbnail records which thumbnails exist in a key-value store. Metron kept it in
Redis (``redis_kvstore``), which sorl-thumbnail deprecates; it now uses the default
cached database store (``thumbnail_kvstore`` table). Both hold the same keys and values,
so copying them saves regenerating, and re-reading from storage, every thumbnail.

Run it once with the new release, before restarting the web container on it (as
``collectstatic`` is run in DEPLOYMENT.md), while the running site still uses the Redis
store: then no thumbnail is made, and no image deleted, in the database store before the
copy, and nothing in the database is left out of date. It is also safe to run later:

- an image record the database store already has is kept, being as new or newer;
- an image's thumbnail list is merged, so neither store's thumbnails are forgotten
  (sorl deletes the thumbnails a list names when the image is replaced or deleted);
- each record it writes is dropped from the cache, so a miss cached meanwhile can't
  hide it.

It only reads Redis. Once it has run, the old keys can be removed; in production, where
Redis runs in the metron-redis container::

    podman exec metron-redis redis-cli --scan --pattern 'sorl-thumbnail*' \
        | xargs -r podman exec -i metron-redis redis-cli del
"""

import argparse
from itertools import batched
from urllib.parse import urlsplit, urlunsplit

import redis
from decouple import config
from django.core.cache import caches
from django.core.management.base import BaseCommand
from sorl.thumbnail.conf import settings as thumbnail_settings
from sorl.thumbnail.helpers import deserialize, serialize
from sorl.thumbnail.kvstores.base import add_prefix
from sorl.thumbnail.models import KVStore

#: Marks the key of an image's list of thumbnails, e.g. "sorl-thumbnail||thumbnails||ab".
THUMBNAILS_MARK = add_prefix("", "thumbnails")


def _default_redis_url():
    """Where the old store was: ``THUMBNAIL_REDIS_HOST``, port 6379 and database 0, as
    the old settings had it, or, without that variable, ``REDIS_URL``: every documented
    setup keeps both in the same Redis.
    """
    if host := config("THUMBNAIL_REDIS_HOST", default=""):
        return f"redis://{host}:6379/0"
    return config("REDIS_URL", default="redis://localhost:6379/0")


def _positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def _redacted(url):
    """``url`` without its password, to show which Redis was read."""
    parts = urlsplit(url)
    if parts.password is None:
        return url
    netloc = parts.netloc.replace(f":{parts.password}@", ":***@", 1)
    return urlunsplit(parts._replace(netloc=netloc))


def _merged_list(current, old):
    """The thumbnail list ``current`` with the thumbnails only ``old`` names added."""
    names = deserialize(current)
    return serialize(names + [name for name in deserialize(old) if name not in names])


class Command(BaseCommand):
    help = "Copy sorl-thumbnail's records from its old Redis store to the database."

    def add_arguments(self, parser):
        parser.add_argument(
            "--redis-url",
            default=_default_redis_url(),
            help="The old store's Redis (default: THUMBNAIL_REDIS_HOST, port 6379, db 0; "
            "else REDIS_URL).",
        )
        parser.add_argument("--batch-size", type=_positive_int, default=1000)
        parser.add_argument(
            "--dry-run", action="store_true", help="Count the records without copying them."
        )

    def handle(self, *args, **options):
        url = options["redis_url"]
        self.stdout.write(f"Reading sorl-thumbnail records from {_redacted(url)}")
        connection = redis.from_url(url)
        cache = caches[thumbnail_settings.THUMBNAIL_CACHE]
        batch_size = options["batch_size"]
        pattern = f"{thumbnail_settings.THUMBNAIL_KEY_PREFIX}*"
        read = added = merged = 0
        keys_found = connection.scan_iter(match=pattern, count=batch_size)
        # The last batch may be shorter.
        for keys in batched(keys_found, batch_size, strict=False):
            # A key can expire between the scan and the read: its value is then None. A
            # dict, as SCAN can return a key twice.
            records = {
                key.decode(): value.decode()
                for key, value in zip(keys, connection.mget(keys), strict=True)
                if value is not None
            }
            read += len(records)
            if options["dry_run"]:
                continue
            existing = dict(KVStore.objects.filter(key__in=records).values_list("key", "value"))
            new = [
                KVStore(key=key, value=value)
                for key, value in records.items()
                if key not in existing
            ]
            updates = []
            for key, current in existing.items():
                if THUMBNAILS_MARK in key:
                    value = _merged_list(current, records[key])
                    if value != current:
                        updates.append(KVStore(key=key, value=value))
            # ignore_conflicts: a record the site has written since the lookup is newer.
            KVStore.objects.bulk_create(new, ignore_conflicts=True)
            KVStore.objects.bulk_update(updates, ["value"])
            # A miss cached for any of these (for ten years) would hide them.
            cache.delete_many([record.key for record in (*new, *updates)])
            added += len(new)
            merged += len(updates)
        if options["dry_run"]:
            self.stdout.write(f"Found {read} records in Redis; copied none (dry run).")
        elif not read:
            self.stdout.write(
                self.style.WARNING("Found no records: is this the Redis the old store used?")
            )
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    f"Read {read} records from Redis: added {added}, merged {merged} "
                    "thumbnail lists, and kept the rest, which the database already had."
                )
            )

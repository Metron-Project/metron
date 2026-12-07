"""Copy sorl-thumbnail's records from its old Redis key-value store to the database.

sorl-thumbnail records which thumbnails exist in a key-value store. Metron kept it in
Redis (``redis_kvstore``), which sorl-thumbnail deprecates; it now uses the default
cached database store (``thumbnail_kvstore`` table). Both hold the same keys and values,
so copying them saves regenerating, and re-reading from storage, every thumbnail.

Run it once, after deploying the switch. Records the new store has written since are
kept, not overwritten. It only reads Redis: once it has run, the old keys can be removed
with ``redis-cli --scan --pattern 'sorl-thumbnail*' | xargs redis-cli del``.
"""

from itertools import batched

import redis
from decouple import config
from django.core.management.base import BaseCommand
from sorl.thumbnail.conf import settings as thumbnail_settings
from sorl.thumbnail.models import KVStore


def _default_redis_url():
    """Where the old store was: ``THUMBNAIL_REDIS_HOST``, port 6379, database 0."""
    host = config("THUMBNAIL_REDIS_HOST", default="localhost")
    return f"redis://{host}:6379/0"


class Command(BaseCommand):
    help = "Copy sorl-thumbnail's records from its old Redis store to the database."

    def add_arguments(self, parser):
        parser.add_argument(
            "--redis-url",
            default=_default_redis_url(),
            help="The old store's Redis (default: THUMBNAIL_REDIS_HOST, port 6379, db 0).",
        )
        parser.add_argument("--batch-size", type=int, default=1000)
        parser.add_argument(
            "--dry-run", action="store_true", help="Count the records without copying them."
        )

    def handle(self, *args, **options):
        connection = redis.from_url(options["redis_url"])
        batch_size = options["batch_size"]
        pattern = f"{thumbnail_settings.THUMBNAIL_KEY_PREFIX}*"
        found = 0
        keys_found = connection.scan_iter(match=pattern, count=batch_size)
        # The last batch may be shorter.
        for keys in batched(keys_found, batch_size, strict=False):
            # A key can expire between the scan and the read: its value is then None.
            records = [
                KVStore(key=key.decode(), value=value.decode())
                for key, value in zip(keys, connection.mget(keys), strict=True)
                if value is not None
            ]
            found += len(records)
            if not options["dry_run"]:
                # ignore_conflicts: a record the new store has written since is newer.
                KVStore.objects.bulk_create(records, ignore_conflicts=True)
        if options["dry_run"]:
            self.stdout.write(f"Found {found} records in Redis; copied none (dry run).")
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    f"Copied {found} records from Redis to the database "
                    "(any it already had were kept)."
                )
            )

from pathlib import Path

from django.conf import settings
from django.core import serializers
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

DEFAULT_DIRECTORY = Path(settings.BASE_DIR) / "comicsdb" / "fixtures"

# File extensions loaddata understands, mapped to their serializer format.
FORMATS = {"json": "json", "jsonl": "jsonl", "xml": "xml", "yaml": "yaml", "yml": "yaml"}


def fixture_models(path: Path) -> set:
    """Return the models a fixture file has rows for, without touching the database."""
    with path.open(encoding="utf-8") as stream:
        return {
            obj.object._meta.model
            for obj in serializers.deserialize(FORMATS[path.suffix[1:]], stream)
        }


class Command(BaseCommand):
    help = (
        "Load every fixture in a directory (default comicsdb/fixtures) whose tables are all "
        "empty. A fixture with a table that already has rows is skipped, so a restored "
        "database and local edits are never overwritten. A fixture that fails to load, for "
        "example because it refers to rows that don't exist, is rolled back and reported."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "directory",
            nargs="?",
            type=Path,
            default=DEFAULT_DIRECTORY,
            help="Directory of fixture files (default: comicsdb/fixtures).",
        )

    def handle(self, *args, **options):
        directory: Path = options["directory"]
        if not directory.is_dir():
            msg = f"Fixture directory not found: {directory}"
            raise CommandError(msg)

        fixtures = sorted(p for p in directory.iterdir() if p.suffix[1:] in FORMATS)
        if not fixtures:
            self.stdout.write(f"No fixtures in {directory}.")
            return

        for path in fixtures:
            models = fixture_models(path)
            if populated := sorted(m._meta.db_table for m in models if m.objects.exists()):
                self.stdout.write(f"Skipping {path.name}: {', '.join(populated)} has data.")
                continue
            try:
                # loaddata runs in a transaction, so a failure leaves nothing behind.
                call_command("loaddata", str(path), verbosity=0)
            except Exception as error:  # noqa: BLE001 - report any failure and go on
                reason = str(error).strip().splitlines()[-1]
                self.stderr.write(self.style.WARNING(f"Could not load {path.name}: {reason}"))
                continue
            self.stdout.write(self.style.SUCCESS(f"Loaded {path.name}."))

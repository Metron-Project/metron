import json
import posixpath
from collections import defaultdict
from pathlib import Path

from django.apps import apps
from django.core.files.storage import Storage
from django.core.management.base import BaseCommand, CommandError
from django.db.models import ImageField, Model
from django.utils import timezone


def image_fields(labels: list[str] | None = None) -> list[tuple[type[Model], ImageField]]:
    """
    Return every concrete ImageField of the installed models.

    Args:
        labels: Only these models, as 'app_label.ModelName'. All models if empty.

    Returns:
        Each model with one of its image fields, sorted by model label and field name.
    """
    if labels:
        try:
            models = [apps.get_model(label) for label in labels]
        except (LookupError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
    else:
        models = apps.get_models()
    fields = [
        (model, field)
        for model in models
        for field in model._meta.concrete_fields
        if isinstance(field, ImageField)
    ]
    if labels and not fields:
        raise CommandError(f"No image fields on: {', '.join(labels)}")
    return sorted(fields, key=lambda item: (item[0]._meta.label, item[1].name))


def stored_files(storage: Storage, directory: str) -> set[str]:
    """Return the names of the files in one directory of a storage, as full paths."""
    try:
        _dirs, files = storage.listdir(directory)
    except FileNotFoundError:
        # A filesystem storage raises for a missing directory; S3 just lists nothing.
        return set()
    return {posixpath.join(directory, name) for name in files}


def find_missing(model: type[Model], field: ImageField) -> tuple[int, list[tuple[int, str]]]:
    """
    Find the rows of a model whose image file is missing from the field's storage.

    Each directory is listed once, instead of a request per image, which on S3 would be a
    HEAD request for each of hundreds of thousands of covers.

    Args:
        model: The model to check.
        field: Its image field.

    Returns:
        The number of rows with an image, and each one whose file is missing as its
        primary key and image name, sorted by primary key.
    """
    rows = (
        model._default_manager.exclude(**{f"{field.name}__isnull": True})
        .exclude(**{field.name: ""})
        .values_list("pk", field.name)
    )
    by_directory: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for pk, name in rows.iterator():
        by_directory[posixpath.dirname(name)].append((pk, name))

    missing = []
    for directory, entries in by_directory.items():
        present = stored_files(field.storage, directory)
        missing += [(pk, name) for pk, name in entries if name not in present]
    return sum(len(entries) for entries in by_directory.values()), sorted(missing)


class Command(BaseCommand):
    help = "Report model images whose files are missing from storage. Changes nothing."

    def add_arguments(self, parser):
        """
        Add command line arguments for the find_missing_images management command.

        Args:
            parser: The parser object to which the arguments are added.

        Returns:
            None
        """
        parser.add_argument(
            "--model",
            action="append",
            dest="models",
            metavar="APP_LABEL.MODEL",
            help="Only check this model, e.g. comicsdb.Variant. Repeat for more than one.",
        )
        parser.add_argument(
            "--output", type=Path, help="JSON file to export the missing images to."
        )

    def handle(self, *args, **options):
        """
        Check every image of the selected models against its storage, report the missing
        ones, and optionally export them to a JSON file.

        Args:
            *args: Variable length argument list.
            **options: Keyword arguments containing the models, output path and verbosity.

        Returns:
            None
        """
        verbosity = options["verbosity"]
        results = []
        total_missing = 0
        for model, field in image_fields(options["models"]):
            label = f"{model._meta.label}.{field.name}"
            checked, missing = find_missing(model, field)
            total_missing += len(missing)
            style = self.style.WARNING if missing else self.style.SUCCESS
            self.stdout.write(style(f"{label}: {len(missing)} missing of {checked}"))
            if verbosity > 1:
                for pk, name in missing:
                    self.stdout.write(f"  {pk}: {name}")
            results.append(
                {
                    "model": model._meta.label,
                    "field": field.name,
                    "checked": checked,
                    "missing": [{"id": pk, "image": name} for pk, name in missing],
                }
            )

        if output := options["output"]:
            export = {"generated": timezone.now().isoformat(), "results": results}
            output.write_text(json.dumps(export, indent=2))
            self.stdout.write(f"Exported missing images to '{output}'")

        self.stdout.write(f"Total missing: {total_missing}")

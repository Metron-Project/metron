"""Reporting model images whose files are missing from storage."""

import json
from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from comicsdb.models import Issue, Variant

pytestmark = pytest.mark.django_db


@pytest.fixture
def media_root(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


def _store(media_root, name):
    path = media_root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"image")


def _find(*args):
    out = StringIO()
    call_command("find_missing_images", *args, stdout=out)
    return out.getvalue()


def test_reports_only_missing_files(media_root, basic_issue):
    _store(media_root, "issue/2026/08/07/present.jpg")
    _store(media_root, "variants/2026/08/07/present.jpg")
    Issue.objects.filter(pk=basic_issue.pk).update(image="issue/2026/08/07/present.jpg")
    present = Variant.objects.create(issue=basic_issue, image="variants/2026/08/07/present.jpg")
    same_dir = Variant.objects.create(issue=basic_issue, image="variants/2026/08/07/gone.jpg")
    no_dir = Variant.objects.create(issue=basic_issue, image="variants/2020/01/01/gone.jpg")

    out = _find("--model", "comicsdb.Issue", "--model", "comicsdb.Variant", "-v", "2")

    assert "comicsdb.Issue.image: 0 missing of 1" in out
    assert "comicsdb.Variant.image: 2 missing of 3" in out
    assert f"  {same_dir.pk}: variants/2026/08/07/gone.jpg" in out
    assert f"  {no_dir.pk}: variants/2020/01/01/gone.jpg" in out
    assert f"  {present.pk}:" not in out
    assert "Total missing: 2" in out


def test_skips_blank_images(media_root, basic_issue):
    out = _find("--model", "comicsdb.Issue")

    assert "comicsdb.Issue.image: 0 missing of 0" in out


def test_checks_every_image_field_by_default(media_root):
    out = _find()

    assert "comicsdb.Variant.image:" in out
    assert "users.CustomUser.image:" in out
    assert "reading_lists.ReadingList.image:" in out


def test_exports_json(media_root, basic_issue, tmp_path):
    variant = Variant.objects.create(issue=basic_issue, image="variants/2026/08/07/gone.jpg")
    output = tmp_path / "missing.json"

    _find("--model", "comicsdb.Variant", "--output", str(output))

    export = json.loads(output.read_text())
    assert export["results"] == [
        {
            "model": "comicsdb.Variant",
            "field": "image",
            "checked": 1,
            "missing": [{"id": variant.pk, "image": "variants/2026/08/07/gone.jpg"}],
        }
    ]


@pytest.mark.parametrize("label", ["comicsdb.Nope", "nope", "comicsdb.Series"])
def test_rejects_unknown_models_and_models_without_images(label):
    with pytest.raises(CommandError):
        _find("--model", label)

"""Tests for Variant history tracking."""

from io import BytesIO

from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from comicsdb.models.variant import Variant

HTML_REDIRECT_CODE = 302
HTTP_201_CREATED = 201
HTTP_200_OK = 200


def _png(name="variant.png"):
    image = BytesIO()
    Image.new("RGB", (1, 1)).save(image, format="PNG")
    return SimpleUploadedFile(name, image.getvalue(), "image/png")


def _issue_form_data(issue, **variants):
    return {
        "series": issue.series.pk,
        "number": issue.number,
        "cover_date": issue.cover_date,
        "rating": issue.rating.pk,
        **{
            f"{prefix}-{field}": "0"
            for prefix in ("credits", "variants", "attribution")
            for field in ("TOTAL_FORMS", "INITIAL_FORMS")
        },
        **variants,
    }


def test_variant_history_created_on_save(basic_issue):
    variant = Variant.objects.create(issue=basic_issue, name="Cover B", image="variants/b.jpg")

    assert variant.history.count() == 1
    record = variant.history.get()
    assert record.history_type == "+"
    assert record.name == "Cover B"
    assert record.issue_id == basic_issue.pk


def test_variant_change_tracked(basic_issue):
    variant = Variant.objects.create(issue=basic_issue, name="Cover B", image="variants/b.jpg")
    variant.name = "Cover C"
    variant.save()

    latest, previous = variant.history.all()[:2]
    assert latest.history_type == "~"
    delta = latest.diff_against(previous)
    assert [(c.field, c.old, c.new) for c in delta.changes] == [("name", "Cover B", "Cover C")]


def test_variant_deletion_tracked(basic_issue):
    variant = Variant.objects.create(issue=basic_issue, name="Cover B", image="variants/b.jpg")
    variant_id = variant.pk
    variant.delete()

    records = Variant.history.filter(id=variant_id)
    assert records.count() == 2
    assert records.first().history_type == "-"
    # Deleted variants stay findable by issue.
    assert Variant.history.filter(issue_id=basic_issue.pk).count() == 2


def test_issue_form_variant_history_user(settings, tmp_path, auto_login_user, basic_issue):
    """Variants added, changed and deleted via the issue form record the editor."""
    settings.MEDIA_ROOT = tmp_path
    changed = Variant.objects.create(issue=basic_issue, name="Cover B", image=_png("b.png"))
    deleted = Variant.objects.create(issue=basic_issue, name="Cover C", image=_png("c.png"))
    client, user = auto_login_user()

    data = _issue_form_data(
        basic_issue,
        **{
            "variants-TOTAL_FORMS": "3",
            "variants-INITIAL_FORMS": "2",
            "variants-0-id": changed.pk,
            "variants-0-issue": basic_issue.pk,
            "variants-0-name": "Cover B2",
            "variants-1-id": deleted.pk,
            "variants-1-issue": basic_issue.pk,
            "variants-1-name": "Cover C",
            "variants-1-DELETE": "on",
            "variants-2-name": "Cover D",
            "variants-2-image": _png("d.png"),
        },
    )
    resp = client.post(reverse("issue:update", kwargs={"slug": basic_issue.slug}), data=data)
    assert resp.status_code == HTML_REDIRECT_CODE

    added = Variant.objects.get(issue=basic_issue, name="Cover D")
    assert added.history.get().history_user == user

    latest_change = changed.history.first()
    assert latest_change.history_type == "~"
    assert latest_change.history_user == user

    latest_delete = Variant.history.filter(id=deleted.pk).first()
    assert latest_delete.history_type == "-"
    assert latest_delete.history_user == user


def test_api_variant_history_user(
    settings, tmp_path, create_editor_group, api_client_with_staff_credentials, basic_issue
):
    settings.MEDIA_ROOT = tmp_path
    create_editor_group.permissions.add(
        *Permission.objects.filter(codename__in=["add_variant", "change_variant"])
    )
    client = api_client_with_staff_credentials

    resp = client.post(
        reverse("api:variant-list"),
        data={"issue": basic_issue.pk, "image": _png(), "name": "Cover B"},
    )
    assert resp.status_code == HTTP_201_CREATED
    variant = Variant.objects.get(pk=resp.data["id"])
    user = variant.history.get().history_user
    assert user is not None
    assert user.is_staff

    resp = client.patch(
        reverse("api:variant-detail", kwargs={"pk": variant.pk}), data={"name": "Cover C"}
    )
    assert resp.status_code == HTTP_200_OK
    latest = variant.history.first()
    assert latest.history_type == "~"
    assert latest.history_user == user

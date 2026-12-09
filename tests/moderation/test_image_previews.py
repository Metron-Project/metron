"""Image changes on a changeset's page: previews of the files it replaces and uploads."""

from django.core.files.base import ContentFile
from django.urls import reverse

from moderation import diff, held
from moderation.models import Tier
from moderation.review import approve, reject
from tests.moderation.helpers import client_for, replace_image


def _variant_image_change(changeset):
    [variants] = [f for f in held.describe(changeset).formsets if f.rows]
    return next(change for change in variants.rows[0].changes if change.new == "cover.png")


def test_a_held_upload_links_to_its_preview(held_with_image):
    changeset, _pending = held_with_image

    change = _variant_image_change(changeset)

    assert change.new_url == reverse("moderation:file", args=[changeset.pk, "variants-0-image"])


def test_a_held_upload_is_served_to_its_reviewer(held_with_image, user_at):
    changeset, pending = held_with_image
    url = reverse("moderation:file", args=[changeset.pk, "variants-0-image"])

    response = client_for(user_at(Tier.T2)).get(url)

    assert response.status_code == 200
    assert response["Content-Type"] == "image/png"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Cache-Control"] == "private, no-cache"
    with held.pending_storage().open(pending, "rb") as stored:
        assert response.content == stored.read()


def test_a_held_upload_is_served_as_the_type_pillow_detects(held_with_image, user_at):
    changeset, pending = held_with_image
    storage = held.pending_storage()
    with storage.open(pending, "rb") as stored:
        renamed = storage.save(f"{pending}.qoi", ContentFile(stored.read()))
    changeset.files["variants-0-image"] = renamed
    changeset.save(update_fields=["files"])
    url = reverse("moderation:file", args=[changeset.pk, "variants-0-image"])

    response = client_for(user_at(Tier.T2)).get(url)

    assert response.status_code == 200
    assert response["Content-Type"] == "image/png"


def test_a_held_file_that_isnt_an_image_isnt_served(held_with_image, user_at):
    changeset, pending = held_with_image
    storage = held.pending_storage()
    storage.delete(pending)
    storage.save(pending, ContentFile(b"<svg></svg>"))
    url = reverse("moderation:file", args=[changeset.pk, "variants-0-image"])

    assert client_for(user_at(Tier.T2)).get(url).status_code == 404


def test_a_held_upload_is_served_to_its_contributor(held_with_image, t0_client):
    changeset, _pending = held_with_image
    url = reverse("moderation:file", args=[changeset.pk, "variants-0-image"])

    assert t0_client.get(url).status_code == 200


def test_a_held_upload_isnt_served_to_others(held_with_image, user_at):
    changeset, _pending = held_with_image
    url = reverse("moderation:file", args=[changeset.pk, "variants-0-image"])

    assert client_for(user_at(Tier.T0)).get(url).status_code == 403


def test_an_unknown_upload_isnt_served(held_with_image, user_at):
    changeset, _pending = held_with_image
    url = reverse("moderation:file", args=[changeset.pk, "image"])

    assert client_for(user_at(Tier.T2)).get(url).status_code == 404


def test_a_rejected_changes_upload_isnt_shown(held_with_image, user_at):
    changeset, _pending = held_with_image
    reviewer = user_at(Tier.T2)
    reject(changeset, reviewer, "Not the right cover.")
    changeset.refresh_from_db()
    url = reverse("moderation:file", args=[changeset.pk, "variants-0-image"])

    assert _variant_image_change(changeset).new_url == ""
    assert client_for(reviewer).get(url).status_code == 404


def test_the_detail_page_shows_the_preview(held_with_image, user_at):
    changeset, _pending = held_with_image
    url = reverse("moderation:file", args=[changeset.pk, "variants-0-image"])

    page = client_for(user_at(Tier.T2)).get(reverse("moderation:detail", args=[changeset.pk]))

    assert f'src="{url}"' in page.content.decode()


def _image_change(changeset):
    records, _hidden = diff.describe(changeset)
    return next(c for record in records for c in record.delta.changes if c.field == "image")


def test_a_live_image_change_links_to_both_files(
    arc_with_image, django_capture_on_commit_callbacks, website_request
):
    arc = arc_with_image
    good = arc.image
    changeset = replace_image(arc, django_capture_on_commit_callbacks)
    arc.refresh_from_db()

    change = _image_change(changeset)

    assert (change.old_url, change.new_url) == (good.url, arc.image.url)


def test_a_deleted_file_has_no_preview(
    arc_with_image, django_capture_on_commit_callbacks, website_request
):
    arc = arc_with_image
    good = arc.image
    changeset = replace_image(arc, django_capture_on_commit_callbacks)
    arc.refresh_from_db()
    arc.image.storage.delete(arc.image.name)

    change = _image_change(changeset)

    assert (change.old_url, change.new_url) == (good.url, "")


def test_a_decided_live_image_change_has_no_previews(
    arc_with_image, reviewer, django_capture_on_commit_callbacks, website_request
):
    changeset = replace_image(arc_with_image, django_capture_on_commit_callbacks)
    with django_capture_on_commit_callbacks(execute=True):
        approve(changeset, reviewer)
    changeset.refresh_from_db()

    assert not getattr(_image_change(changeset), "old_url", "")

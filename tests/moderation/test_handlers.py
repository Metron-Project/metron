"""Replaying a submitted form through ``moderation.handlers``.

Held changes are saved later, on the contributor's behalf, by rebuilding the view's form
and formsets from the stored data. These tests check that path saves exactly what the
live views do.
"""

from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.http import QueryDict
from django.utils.datastructures import MultiValueDict
from PIL import Image

from comicsdb.models import Credits, Issue, Publisher
from comicsdb.views.mixins import FormsetEditMixin
from moderation.handlers import HANDLERS, bind_forms, get_view_class, handler_key

LEGACY_UPC = "0714860246207"


def _query_dict(data):
    query_dict = QueryDict(mutable=True)
    for key, value in data.items():
        if isinstance(value, list):
            query_dict.setlist(key, [str(v) for v in value])
        else:
            query_dict[key] = str(value)
    return query_dict


def _replay(key, data, user, instance=None):
    view, form, formsets = bind_forms(key, _query_dict(data), instance=instance)
    assert form.is_valid(), form.errors
    assert view.formsets_valid(form, formsets)
    with transaction.atomic():
        return view.save_forms(form, formsets, user)


@pytest.mark.parametrize("key", sorted(HANDLERS))
def test_every_handler_imports(key):
    view_class = get_view_class(key)
    assert issubclass(view_class, FormsetEditMixin)
    assert view_class.creates_object is key.endswith(".create")


def test_handler_key():
    assert handler_key(Issue, "update") == "issue.update"
    assert handler_key(Publisher, "create") == "publisher.create"
    with pytest.raises(KeyError):
        handler_key(Credits, "update")


def test_replay_publisher_create(create_user):
    contributor = create_user()
    # The create form's attribution formset uses the default generic formset prefix.
    data = {
        "name": "Image Comics",
        "country": "US",
        "comicsdb-attribution-content_type-object_id-TOTAL_FORMS": 1,
        "comicsdb-attribution-content_type-object_id-INITIAL_FORMS": 0,
        "comicsdb-attribution-content_type-object_id-0-source": "W",
        "comicsdb-attribution-content_type-object_id-0-url": (
            "https://en.wikipedia.org/wiki/Image_Comics"
        ),
    }

    publisher = _replay("publisher.create", data, contributor)

    publisher.refresh_from_db()
    assert publisher.name == "Image Comics"
    assert publisher.created_by == contributor
    assert publisher.edited_by == contributor
    assert publisher.attribution.get().url == "https://en.wikipedia.org/wiki/Image_Comics"


def test_replay_publisher_update(create_user, publisher):
    contributor = create_user()
    data = {
        "name": "DC",
        "country": "US",
        "desc": "Updated description.",
        "attribution-TOTAL_FORMS": 0,
        "attribution-INITIAL_FORMS": 0,
    }

    _replay("publisher.update", data, contributor, instance=publisher)

    publisher.refresh_from_db()
    assert publisher.name == "DC"
    assert publisher.desc == "Updated description."
    assert publisher.edited_by == contributor
    assert publisher.created_by != contributor


def test_replay_issue_update_with_credits(create_user, issue, creator, writer):
    contributor = create_user()
    data = {
        "series": issue.series.pk,
        "number": issue.number,
        "cover_date": issue.cover_date,
        "rating": issue.rating.pk,
        "variants-TOTAL_FORMS": 0,
        "variants-INITIAL_FORMS": 0,
        "attribution-TOTAL_FORMS": 0,
        "attribution-INITIAL_FORMS": 0,
        "credits-TOTAL_FORMS": 1,
        "credits-INITIAL_FORMS": 0,
        "credits-0-creator": creator.pk,
        "credits-0-role": [writer.pk],
        "page": 32,
    }

    _replay("issue.update", data, contributor, instance=issue)

    issue.refresh_from_db()
    assert issue.page == 32
    assert issue.edited_by == contributor
    credit = Credits.objects.get(issue=issue)
    assert credit.creator == creator
    assert list(credit.role.all()) == [writer]


def test_replay_invalid_data_is_reported(create_user, issue):
    data = {
        "series": issue.series.pk,
        "number": "",
        "credits-TOTAL_FORMS": 0,
        "credits-INITIAL_FORMS": 0,
        "variants-TOTAL_FORMS": 0,
        "variants-INITIAL_FORMS": 0,
        "attribution-TOTAL_FORMS": 0,
        "attribution-INITIAL_FORMS": 0,
    }
    _view, form, _formsets = bind_forms("issue.update", _query_dict(data), instance=issue)
    assert not form.is_valid()
    assert "number" in form.errors


@pytest.mark.parametrize(
    ("saved_date", "submitted_date", "valid"),
    [("2023-01-01", "1976-07-01", True), ("1976-07-01", "2023-01-01", False)],
    ids=["new_date_allows_upc", "new_date_rejects_upc"],
)
def test_replay_issue_update_checks_variant_upc_against_submitted_cover_date(
    issue, saved_date, submitted_date, valid
):
    # A legacy UPC without a check digit is only valid before 1993, so the variant must be
    # checked against the cover date in the held change, not the one saved on the issue.
    Issue.objects.filter(pk=issue.pk).update(cover_date=saved_date)
    issue.refresh_from_db()
    image = BytesIO()
    Image.new("RGB", (1, 1)).save(image, format="PNG")
    data = {
        "series": issue.series.pk,
        "number": issue.number,
        "cover_date": submitted_date,
        "rating": issue.rating.pk,
        "credits-TOTAL_FORMS": 0,
        "credits-INITIAL_FORMS": 0,
        "attribution-TOTAL_FORMS": 0,
        "attribution-INITIAL_FORMS": 0,
        "variants-TOTAL_FORMS": 1,
        "variants-INITIAL_FORMS": 0,
        "variants-0-name": "Variant",
        "variants-0-upc": LEGACY_UPC,
    }
    files = MultiValueDict(
        {"variants-0-image": [SimpleUploadedFile("v.png", image.getvalue(), "image/png")]}
    )

    view, form, formsets = bind_forms(
        "issue.update", _query_dict(data), files=files, instance=issue
    )

    assert form.is_valid(), form.errors
    assert view.formsets_valid(form, formsets) is valid
    assert ("upc" not in formsets["variants"].forms[0].errors) is valid


def test_bind_forms_update_needs_instance():
    # E.g. a held update whose object was deleted before it was approved.
    with pytest.raises(ValueError, match="needs an instance"):
        bind_forms("issue.update", _query_dict({}))


def test_bind_forms_update_of_deleted_object(publisher):
    publisher.delete()
    with pytest.raises(ValueError, match="no longer exists"):
        bind_forms("publisher.update", _query_dict({}), instance=publisher)


def test_bind_forms_wrong_model(issue):
    with pytest.raises(ValueError, match="edits Publisher objects, not Issue"):
        bind_forms("publisher.update", _query_dict({}), instance=issue)


def test_bind_forms_create_takes_no_instance(publisher):
    with pytest.raises(ValueError, match="takes no instance"):
        bind_forms("publisher.create", _query_dict({}), instance=publisher)


def test_bind_forms_leaves_instance_unchanged(publisher):
    original_name = publisher.name
    data = {
        "name": "Renamed",
        "country": "US",
        "attribution-TOTAL_FORMS": 0,
        "attribution-INITIAL_FORMS": 0,
    }

    view, form, _formsets = bind_forms("publisher.update", _query_dict(data), instance=publisher)

    assert form.is_valid(), form.errors
    assert form.instance.name == "Renamed"
    assert view.object is form.instance
    assert publisher.name == original_name

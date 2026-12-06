"""Replaying a submitted form through ``moderation.handlers``.

Held changes are saved later, on the contributor's behalf, by rebuilding the view's form
and formsets from the stored data. These tests check that path saves exactly what the
live views do.
"""

import pytest
from django.db import transaction
from django.http import QueryDict

from comicsdb.models import Credits, Issue, Publisher
from comicsdb.views.mixins import FormsetEditMixin
from moderation.handlers import HANDLERS, bind_forms, get_view_class, handler_key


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

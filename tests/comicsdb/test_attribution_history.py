"""Tests for Attribution history tracking."""

from django.contrib.contenttypes.models import ContentType
from django.urls import reverse

from comicsdb.models.attribution import Attribution

HTML_REDIRECT_CODE = 302
WIKIPEDIA_URL = "https://en.wikipedia.org/wiki/World_War_Hulk"
GCD_URL = "https://www.comics.org/issue/1/"


def _attribution(obj, source=Attribution.Source.WIKIPEDIA, url=WIKIPEDIA_URL):
    return Attribution.objects.create(
        content_type=ContentType.objects.get_for_model(obj),
        object_id=obj.pk,
        source=source,
        url=url,
    )


def _formset_data(prefix, *forms, initial=0):
    data = {f"{prefix}-TOTAL_FORMS": len(forms), f"{prefix}-INITIAL_FORMS": initial}
    for i, fields in enumerate(forms):
        data.update({f"{prefix}-{i}-{name}": value for name, value in fields.items()})
    return data


def test_attribution_history_created_on_save(wwh_arc):
    attribution = _attribution(wwh_arc)

    record = attribution.history.get()
    assert record.history_type == "+"
    assert (record.source, record.url, record.object_id) == ("W", WIKIPEDIA_URL, wwh_arc.pk)


def test_attribution_change_and_deletion_tracked(wwh_arc):
    attribution = _attribution(wwh_arc)
    attribution.url = GCD_URL
    attribution.source = Attribution.Source.GCD
    attribution.save()
    attribution_id = attribution.pk
    attribution.delete()

    deleted, changed, created = Attribution.history.filter(id=attribution_id)
    assert [r.history_type for r in (deleted, changed, created)] == ["-", "~", "+"]
    assert {c.field for c in changed.diff_against(created).changes} == {"source", "url"}


def test_arc_form_attribution_history_user(auto_login_user, wwh_arc):
    """Attributions added, changed and deleted via a model's form record the editor."""
    changed = _attribution(wwh_arc)
    deleted = _attribution(wwh_arc, url="https://en.wikipedia.org/wiki/Hulk")
    client, user = auto_login_user()

    data = {
        "name": wwh_arc.name,
        **_formset_data(
            "attribution",
            {"id": changed.pk, "source": "G", "url": GCD_URL},
            {"id": deleted.pk, "source": "W", "url": deleted.url, "DELETE": "on"},
            {"source": "M", "url": "https://www.marvel.com/comics/events/world-war-hulk"},
            initial=2,
        ),
    }
    resp = client.post(reverse("arc:update", kwargs={"slug": wwh_arc.slug}), data=data)
    assert resp.status_code == HTML_REDIRECT_CODE

    added = Attribution.objects.get(source="M")
    assert added.history.get().history_user == user

    latest_change = changed.history.first()
    assert (latest_change.history_type, latest_change.history_user) == ("~", user)
    assert latest_change.url == GCD_URL

    latest_delete = Attribution.history.filter(id=deleted.pk).first()
    assert (latest_delete.history_type, latest_delete.history_user) == ("-", user)


def test_issue_form_attribution_history_user(auto_login_user, basic_issue):
    client, user = auto_login_user()
    data = {
        "series": basic_issue.series.pk,
        "number": basic_issue.number,
        "cover_date": basic_issue.cover_date,
        "rating": basic_issue.rating.pk,
        **{
            f"{prefix}-{field}": "0"
            for prefix in ("credits", "variants")
            for field in ("TOTAL_FORMS", "INITIAL_FORMS")
        },
        **_formset_data("attribution", {"source": "G", "url": GCD_URL}),
    }
    resp = client.post(reverse("issue:update", kwargs={"slug": basic_issue.slug}), data=data)
    assert resp.status_code == HTML_REDIRECT_CODE

    record = Attribution.objects.get(url=GCD_URL).history.get()
    assert record.history_user == user
    assert record.content_type == ContentType.objects.get_for_model(basic_issue)
    assert record.object_id == basic_issue.pk

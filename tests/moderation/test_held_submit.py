"""Held changes (#711): submitting them through the edit forms, and what is refused
while one is waiting.
"""

from http import HTTPStatus

import pytest
from django.contrib.messages import get_messages
from django.db import IntegrityError, connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from comicsdb.models import Credits, Issue
from moderation import held
from moderation.mixins import (
    EDITED_SINCE_MESSAGE,
    OTHER_PENDING_MESSAGE,
    OWN_PENDING_MESSAGE,
    ModerationMixin,
)
from moderation.models import ChangeSet, Tier
from moderation.permissions import Permissions
from tests.moderation.conftest import issue_form_data, loaded_base
from tests.moderation.helpers import client_for, credit_fields, held_changeset, png

PUBLISHER_CREATE_PREFIX = "comicsdb-attribution-content_type-object_id"


def test_a_held_change_leaves_the_database_unchanged(
    submit_issue_edit, t0_user, issue, creator, writer
):
    original_desc = issue.desc
    modified = Issue.objects.get(pk=issue.pk).modified

    response = submit_issue_edit(issue, desc="A new description", **credit_fields(creator, writer))

    assert response.status_code == HTTPStatus.FOUND
    assert response.url == issue.get_absolute_url()
    assert "Submitted for review" in str(next(iter(get_messages(response.wsgi_request))))
    issue.refresh_from_db()
    assert issue.desc == original_desc
    assert issue.modified == modified
    assert not Credits.objects.filter(issue=issue).exists()
    changeset = held_changeset()
    assert changeset.status == ChangeSet.Status.PENDING
    assert changeset.contributor == t0_user
    assert changeset.object_id == issue.pk
    assert changeset.handler_key == "issue.update"
    assert changeset.payload["desc"] == ["A new description"]
    assert "csrfmiddlewaretoken" not in changeset.payload
    assert changeset.base_history_date == issue.history.first().history_date
    assert not changeset.high_impact


def test_an_invalid_held_change_shows_the_form_again(submit_issue_edit, issue):
    response = submit_issue_edit(issue, number="")

    assert response.status_code == HTTPStatus.OK
    assert "number" in response.context["form"].errors
    assert not ChangeSet.objects.exists()


def test_publisher_edits_are_held_even_for_t1(moderation_on, user_at, publisher):
    client = client_for(user_at(Tier.T1))

    client.post(
        reverse("publisher:update", kwargs={"slug": publisher.slug}),
        data={
            held.BASE_FIELD: loaded_base(client, publisher),
            "name": "DC",
            "country": "US",
            "attribution-TOTAL_FORMS": 0,
            "attribution-INITIAL_FORMS": 0,
        },
    )

    publisher.refresh_from_db()
    assert publisher.name == "DC Comics"
    changeset = held_changeset()
    assert changeset.high_impact
    assert changeset.handler_key == "publisher.update"


def test_trusted_edits_are_saved(moderation_on, user_at, issue, edit_issue, auto_login_user):
    auto_login_user(user_at(Tier.T2))

    edit_issue(issue, desc="Saved at once")

    issue.refresh_from_db()
    assert issue.desc == "Saved at once"
    assert not ChangeSet.objects.exists()


def test_nothing_is_held_when_moderation_is_off(settings, user_at, issue, edit_issue, client):
    settings.MODERATION_ENABLED = False
    client.force_login(user_at(Tier.T0))

    edit_issue(issue, desc="Saved at once")

    issue.refresh_from_db()
    assert issue.desc == "Saved at once"
    assert not ChangeSet.objects.exists()


def test_the_update_form_is_refused_while_a_change_is_pending(submit_issue_edit, issue, user_at):
    submit_issue_edit(issue, desc="First")
    changeset = held_changeset()
    reviewer_client = client_for(user_at(Tier.T2))
    url = reverse("issue:update", kwargs={"slug": issue.slug})

    page = reviewer_client.get(url)
    response = reviewer_client.post(url, data=issue_form_data(issue, desc="Second"))

    assert "moderation/change_pending.html" in [t.name for t in page.templates]
    assert reverse("moderation:detail", args=[changeset.pk]) in page.content.decode()
    # The submitted form is shown again, so what was typed isn't lost.
    assert response.status_code == HTTPStatus.OK
    form = response.context["form"]
    assert form["desc"].value() == "Second"
    assert form.non_field_errors() == [str(OTHER_PENDING_MESSAGE)]
    issue.refresh_from_db()
    assert issue.desc != "Second"
    assert ChangeSet.objects.count() == 1


def test_a_second_held_edit_is_blocked(submit_issue_edit, issue):
    """E.g. Back and Save again: sent to the issue, told it's their own change."""
    submit_issue_edit(issue, desc="First")

    response = submit_issue_edit(issue, desc="Second")

    assert response.status_code == HTTPStatus.FOUND
    assert response.url == issue.get_absolute_url()
    sent = [str(message) for message in get_messages(response.wsgi_request)]
    assert str(OWN_PENDING_MESSAGE) in sent
    assert held_changeset().payload["desc"] == ["First"]
    assert ChangeSet.objects.count() == 1


def test_a_held_edit_submitted_while_someone_elses_waits_is_shown_again(
    submit_issue_edit, issue, user_at, creator, writer
):
    submit_issue_edit(issue, desc="First")
    client = client_for(user_at(Tier.T0))

    response = client.post(
        reverse("issue:update", kwargs={"slug": issue.slug}),
        data=issue_form_data(issue, desc="Second", **credit_fields(creator, writer)),
    )

    assert response.status_code == HTTPStatus.OK
    assert response.context["form"].non_field_errors() == [str(OTHER_PENDING_MESSAGE)]
    credits_formset = response.context["credits"]
    assert credits_formset.is_bound
    assert credits_formset.forms[0]["creator"].value() == str(creator.pk)
    assert ChangeSet.objects.count() == 1
    assert not Credits.objects.filter(issue=issue).exists()


def test_the_detail_page_hides_the_edit_button(submit_issue_edit, t0_client, issue):
    update_url = reverse("issue:update", kwargs={"slug": issue.slug})
    assert update_url in t0_client.get(issue.get_absolute_url()).content.decode()

    submit_issue_edit(issue, desc="First")

    content = t0_client.get(issue.get_absolute_url()).content.decode()
    assert update_url not in content
    assert "Change pending review" in content


def test_duplicate_credits_are_refused_for_held_users(t0_client, issue):
    response = t0_client.post(reverse("issue:duplicate-credits", kwargs={"slug": issue.slug}))

    assert "edit form" in str(next(iter(get_messages(response.wsgi_request))))


def test_duplicate_credits_are_refused_while_a_change_is_pending(submit_issue_edit, issue, user_at):
    submit_issue_edit(issue, desc="First")
    client = client_for(user_at(Tier.T2))

    response = client.post(reverse("issue:duplicate-credits", kwargs={"slug": issue.slug}))

    assert "waiting for review" in str(next(iter(get_messages(response.wsgi_request))))


def test_shortcuts_arent_refused_when_moderation_is_off(
    submit_issue_edit, settings, issue, user_at
):
    submit_issue_edit(issue, desc="First")
    settings.MODERATION_ENABLED = False
    user = user_at(Tier.T2)

    response = client_for(user).post(
        reverse("issue:duplicate-credits", kwargs={"slug": issue.slug})
    )

    assert held.direct_edit_refusal(Permissions(user), issue) is None
    sent = [str(message) for message in get_messages(response.wsgi_request)]
    assert not any("waiting for review" in message for message in sent)


def test_the_base_is_when_the_form_was_opened(submit_issue_edit, t0_client, issue):
    base = loaded_base(t0_client, issue)

    submit_issue_edit(issue, desc="A new description", **{held.BASE_FIELD: base})

    assert held_changeset().base_history_date == issue.history.first().history_date


def test_an_edit_saved_while_the_form_was_open_refuses_the_change(
    submit_issue_edit, t0_client, issue
):
    base = loaded_base(t0_client, issue)
    edited = Issue.objects.get(pk=issue.pk)
    edited.desc = "Edited meanwhile"
    edited.save()

    response = submit_issue_edit(issue, desc="A new description", **{held.BASE_FIELD: base})

    assert response.status_code == HTTPStatus.OK
    [error] = response.context["form"].non_field_errors()
    assert "edited this since you opened the form" in error
    assert not ChangeSet.objects.exists()


@pytest.mark.parametrize("base", ["", "forged"])
def test_a_form_without_a_valid_base_is_refused(submit_issue_edit, issue, base):
    """Without it, an edit saved while the form was open couldn't be told."""
    response = submit_issue_edit(issue, desc="A new description", **{held.BASE_FIELD: base})

    assert response.context["form"].non_field_errors() == [
        "This form is out of date. Open it again, then make your change."
    ]
    assert not ChangeSet.objects.exists()


def test_a_double_submitted_change_is_reported_as_the_contributors_own(
    submit_issue_edit, t0_client, issue, monkeypatch
):
    base = loaded_base(t0_client, issue)
    submit_issue_edit(issue, desc="A new description", **{held.BASE_FIELD: base})
    # The second request got past the pending check before the first was stored.
    monkeypatch.setattr(ModerationMixin, "_refuse_pending_post", lambda view: None)
    response = t0_client.post(
        reverse("issue:update", kwargs={"slug": issue.slug}),
        data={held.BASE_FIELD: base, **issue_form_data(issue, desc="A new description")},
    )

    assert response.url == issue.get_absolute_url()
    sent = [str(message) for message in get_messages(response.wsgi_request)]
    assert "You've already submitted a change to this for review." in sent
    assert ChangeSet.objects.count() == 1


def test_an_unchanged_form_isnt_held(submit_issue_edit, issue):
    response = submit_issue_edit(issue)

    assert response.status_code == HTTPStatus.OK
    assert response.context["form"].non_field_errors() == ["You haven't changed anything."]
    assert not ChangeSet.objects.exists()


def test_an_unrelated_integrity_error_isnt_reported_as_a_pending_change(
    submit_issue_edit, monkeypatch, issue
):
    def fail(*args, **kwargs):
        raise IntegrityError("something else")

    monkeypatch.setattr(ChangeSet.objects, "create", fail)

    with pytest.raises(IntegrityError):
        submit_issue_edit(issue, desc="A new description")


def test_a_live_edit_from_a_form_opened_before_an_edit_is_refused(moderation_on, issue, user_at):
    """E.g. a held change approved while a trusted editor had the form open."""
    client = client_for(user_at(Tier.T2))
    base = loaded_base(client, issue)
    edited = Issue.objects.get(pk=issue.pk)
    edited.desc = "Approved meanwhile"
    edited.save()

    response = client.post(
        reverse("issue:update", kwargs={"slug": issue.slug}),
        data={held.BASE_FIELD: base, **issue_form_data(issue, desc="Old text")},
    )

    assert response.status_code == HTTPStatus.OK
    assert response.context["form"].non_field_errors() == [str(EDITED_SINCE_MESSAGE)]
    issue.refresh_from_db()
    assert issue.desc == "Approved meanwhile"


def test_a_live_edit_from_a_current_form_is_saved(moderation_on, issue, user_at):
    client = client_for(user_at(Tier.T2))
    base = loaded_base(client, issue)

    response = client.post(
        reverse("issue:update", kwargs={"slug": issue.slug}),
        data={held.BASE_FIELD: base, **issue_form_data(issue, desc="Saved at once")},
    )

    assert response.status_code == HTTPStatus.FOUND
    issue.refresh_from_db()
    assert issue.desc == "Saved at once"


def test_a_live_edit_saved_twice_from_one_form_is_saved(moderation_on, issue, user_at):
    """E.g. a double-clicked Save: the first save isn't someone else's edit."""
    client = client_for(user_at(Tier.T2))
    base = loaded_base(client, issue)
    url = reverse("issue:update", kwargs={"slug": issue.slug})
    client.post(url, data={held.BASE_FIELD: base, **issue_form_data(issue, desc="First")})

    response = client.post(
        url, data={held.BASE_FIELD: base, **issue_form_data(issue, desc="Second")}
    )

    assert response.status_code == HTTPStatus.FOUND
    issue.refresh_from_db()
    assert issue.desc == "Second"


def test_a_live_edit_saved_again_after_someone_elses_edit_is_refused(moderation_on, issue, user_at):
    user = user_at(Tier.T2)
    client = client_for(user)
    base = loaded_base(client, issue)
    url = reverse("issue:update", kwargs={"slug": issue.slug})
    client.post(url, data={held.BASE_FIELD: base, **issue_form_data(issue, desc="Mine")})
    edited = Issue.objects.get(pk=issue.pk)
    edited.desc = "Someone else's"
    edited._history_user = user_at(Tier.T2)
    edited.save()

    response = client.post(
        url, data={held.BASE_FIELD: base, **issue_form_data(issue, desc="Mine again")}
    )

    assert response.status_code == HTTPStatus.OK
    assert response.context["form"].non_field_errors() == [str(EDITED_SINCE_MESSAGE)]
    issue.refresh_from_db()
    assert issue.desc == "Someone else's"


def test_a_double_submitted_create_is_held_once(moderation_on, t0_client):
    data = {
        "name": "Image Comics",
        "country": "US",
        f"{PUBLISHER_CREATE_PREFIX}-TOTAL_FORMS": 0,
        f"{PUBLISHER_CREATE_PREFIX}-INITIAL_FORMS": 0,
    }
    t0_client.post(reverse("publisher:create"), data=data)

    response = t0_client.post(reverse("publisher:create"), data=data)

    changeset = held_changeset()
    assert response.url == reverse("moderation:detail", args=[changeset.pk])
    sent = [str(message) for message in get_messages(response.wsgi_request)]
    assert "You've already submitted this for review." in sent


def test_opening_the_form_reads_its_base_with_the_object_share_locked(
    moderation_on, issue, user_at, creator, writer
):
    """So an edit still being saved is committed first, and can't carry an earlier date;
    but a share lock on the root row only, so readers don't wait on each other or lock
    the object's children.
    """
    Credits.objects.create(issue=issue, creator=creator).role.add(writer)
    client = client_for(user_at(Tier.T0))

    with CaptureQueriesContext(connection) as queries:
        client.get(reverse("issue:update", kwargs={"slug": issue.slug}))

    sql = [q["sql"] for q in queries.captured_queries]
    lock = next(i for i, s in enumerate(sql) if "FOR SHARE" in s and '"comicsdb_issue"' in s)
    history = next(i for i, s in enumerate(sql) if '"comicsdb_historicalissue"' in s)
    assert lock < history
    assert not any("FOR UPDATE" in s for s in sql)


def test_a_live_edit_is_checked_with_the_object_locked(moderation_on, issue, user_at):
    """In the save's transaction, so no edit can commit between the check and the save."""
    client = client_for(user_at(Tier.T2))
    base = loaded_base(client, issue)

    with CaptureQueriesContext(connection) as queries:
        client.post(
            reverse("issue:update", kwargs={"slug": issue.slug}),
            data={held.BASE_FIELD: base, **issue_form_data(issue, desc="Saved at once")},
        )

    sql = [q["sql"] for q in queries.captured_queries]
    lock = next(i for i, s in enumerate(sql) if "FOR UPDATE" in s and '"comicsdb_issue"' in s)
    update = next(i for i, s in enumerate(sql) if s.startswith('UPDATE "comicsdb_issue"'))
    assert lock < update


def test_a_create_with_other_uploads_isnt_a_duplicate(moderation_on, media, t0_client):
    def create(cover):
        return t0_client.post(
            reverse("publisher:create"),
            data={
                "name": "Image Comics",
                "country": "US",
                "image": cover,
                f"{PUBLISHER_CREATE_PREFIX}-TOTAL_FORMS": 0,
                f"{PUBLISHER_CREATE_PREFIX}-INITIAL_FORMS": 0,
            },
        )

    create(png("logo-a.png"))
    create(png("logo-b.png"))

    assert ChangeSet.objects.filter(mode=ChangeSet.Mode.HELD).count() == 2


def _tier_lookups(queries):
    return sum('FROM "moderation_contributorprofile"' in query["sql"] for query in queries)


def test_issue_page_looks_up_the_viewers_tier_once(moderation_on, issue, auto_login_user, user_at):
    """The held-change link, the direct-edit shortcuts and the navbar share one lookup."""
    client, _user = auto_login_user(user_at(Tier.T1))

    with CaptureQueriesContext(connection) as queries:
        response = client.get(issue.get_absolute_url())

    assert response.status_code == HTTPStatus.OK
    assert _tier_lookups(queries) == 1


def test_a_live_edit_looks_up_the_editors_tier_once(moderation_on, contributor, edit_issue, issue):
    """The edit view's is_held check and the queueing of its history records share it."""
    with CaptureQueriesContext(connection) as queries:
        edit_issue(issue, desc="Changed")

    assert _tier_lookups(queries) == 1

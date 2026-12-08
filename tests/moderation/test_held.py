"""Held changes (#711): submitted through the edit forms, stored, and applied only when a
reviewer approves them.
"""

from http import HTTPStatus
from io import BytesIO

import pytest
from django import forms
from django.contrib.contenttypes.models import ContentType
from django.contrib.messages import get_messages
from django.contrib.postgres.forms import SimpleArrayField
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from comicsdb.models import Credits, Issue, Publisher, Series, Variant
from moderation import conf, held
from moderation.models import ChangeSet, GuidelineIssue, ReviewComment, ScoreEvent, Tier
from moderation.review import ReviewError, approve, reject, withdraw
from moderation.services import get_profile
from tests.moderation.conftest import issue_form_data

PUBLISHER_CREATE_PREFIX = "comicsdb-attribution-content_type-object_id"


def _png(name="cover.png"):
    image = BytesIO()
    Image.new("RGB", (2, 2), "red").save(image, format="PNG")
    return SimpleUploadedFile(name, image.getvalue(), content_type="image/png")


def _client_for(user):
    client = Client()
    client.force_login(user)
    return client


@pytest.fixture
def media(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


@pytest.fixture
def t0_user(moderation_on, user_at):
    return user_at(Tier.T0, username="newcomer")


@pytest.fixture
def t0_client(t0_user):
    return _client_for(t0_user)


@pytest.fixture
def submit_issue_edit(t0_client):
    """POST the issue edit form as the T0 user; return the response."""

    def post(issue, files=None, **fields):
        issue.refresh_from_db()
        data = issue_form_data(issue, **fields)
        if files:
            data.update(files)
        return t0_client.post(reverse("issue:update", kwargs={"slug": issue.slug}), data=data)

    return post


def _credit_fields(creator, role):
    return {
        "credits-TOTAL_FORMS": "1",
        "credits-INITIAL_FORMS": "0",
        "credits-0-creator": creator.pk,
        "credits-0-role": [role.pk],
    }


def _held_changeset():
    return ChangeSet.objects.get(mode=ChangeSet.Mode.HELD)


# Submitting.


def test_a_held_change_leaves_the_database_unchanged(
    submit_issue_edit, t0_user, issue, creator, writer
):
    original_desc = issue.desc
    modified = Issue.objects.get(pk=issue.pk).modified

    response = submit_issue_edit(issue, desc="A new description", **_credit_fields(creator, writer))

    assert response.status_code == HTTPStatus.FOUND
    assert response.url == issue.get_absolute_url()
    assert "Submitted for review" in str(next(iter(get_messages(response.wsgi_request))))
    issue.refresh_from_db()
    assert issue.desc == original_desc
    assert issue.modified == modified
    assert not Credits.objects.filter(issue=issue).exists()
    changeset = _held_changeset()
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
    client = _client_for(user_at(Tier.T1))

    client.post(
        reverse("publisher:update", kwargs={"slug": publisher.slug}),
        data={
            "name": "DC",
            "country": "US",
            "attribution-TOTAL_FORMS": 0,
            "attribution-INITIAL_FORMS": 0,
        },
    )

    publisher.refresh_from_db()
    assert publisher.name == "DC Comics"
    changeset = _held_changeset()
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


# One pending change per object.


def test_the_update_form_is_refused_while_a_change_is_pending(submit_issue_edit, issue, user_at):
    submit_issue_edit(issue, desc="First")
    changeset = _held_changeset()
    reviewer_client = _client_for(user_at(Tier.T2))
    url = reverse("issue:update", kwargs={"slug": issue.slug})

    page = reviewer_client.get(url)
    reviewer_client.post(url, data=issue_form_data(issue, desc="Second"))

    assert "moderation/change_pending.html" in [t.name for t in page.templates]
    assert reverse("moderation:detail", args=[changeset.pk]) in page.content.decode()
    issue.refresh_from_db()
    assert issue.desc != "Second"
    assert ChangeSet.objects.count() == 1


def test_a_second_held_edit_is_blocked(submit_issue_edit, issue):
    submit_issue_edit(issue, desc="First")

    response = submit_issue_edit(issue, desc="Second")

    assert "moderation/change_pending.html" in [t.name for t in response.templates]
    assert _held_changeset().payload["desc"] == ["First"]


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
    client = _client_for(user_at(Tier.T2))

    response = client.post(reverse("issue:duplicate-credits", kwargs={"slug": issue.slug}))

    assert "waiting for review" in str(next(iter(get_messages(response.wsgi_request))))


def test_shortcuts_arent_refused_when_moderation_is_off(
    submit_issue_edit, settings, issue, user_at
):
    submit_issue_edit(issue, desc="First")
    settings.MODERATION_ENABLED = False
    user = user_at(Tier.T2)

    response = _client_for(user).post(
        reverse("issue:duplicate-credits", kwargs={"slug": issue.slug})
    )

    assert held.direct_edit_refusal(user, issue) is None
    sent = [str(message) for message in get_messages(response.wsgi_request)]
    assert not any("waiting for review" in message for message in sent)


# Reviewing.


def test_the_diff_shows_changed_fields_and_new_rows(submit_issue_edit, issue, creator, writer):
    submit_issue_edit(issue, desc="A new description", **_credit_fields(creator, writer))

    result = held.describe(_held_changeset())

    assert result.problems == []
    assert [(c.label, c.new) for c in result.fields] == [("Description", "A new description")]
    credit_rows = next(f for f in result.formsets if f.rows)
    [row] = credit_rows.rows
    assert (row.kind, row.label) == ("+", str(creator))


def test_held_changes_are_reviewable_in_the_queue(submit_issue_edit, issue, user_at):
    submit_issue_edit(issue, desc="First")
    client = _client_for(user_at(Tier.T2))

    queue = client.get(reverse("moderation:queue"), {"mode": "held"})
    detail = client.get(reverse("moderation:detail", args=[_held_changeset().pk]))

    assert list(queue.context["changesets"]) == [_held_changeset()]
    assert detail.context["can_review"]
    assert detail.context["held_diff"].fields


def test_approving_applies_the_change_as_the_contributor(
    submit_issue_edit, t0_user, issue, creator, writer, user_at
):
    submit_issue_edit(issue, desc="A new description", **_credit_fields(creator, writer))
    changeset = _held_changeset()
    reviewer = user_at(Tier.T2)

    points = approve(changeset, reviewer)

    issue.refresh_from_db()
    assert issue.desc == "A new description"
    assert issue.edited_by == t0_user
    credit = Credits.objects.get(issue=issue)
    assert list(credit.role.all()) == [writer]
    assert changeset.status == ChangeSet.Status.APPROVED
    assert changeset.reviewer == reviewer
    assert changeset.history_refs
    assert points == changeset.points_awarded > 0
    assert get_profile(t0_user).points == points
    for record in (issue.history.first(), credit.history.first()):
        assert record.history_user == t0_user
        assert record.history_change_reason == f"Approved in review #{changeset.pk}"
    # The replay doesn't open a live changeset.
    assert ChangeSet.objects.count() == 1


def test_approving_through_the_view(submit_issue_edit, issue, user_at):
    submit_issue_edit(issue, desc="A new description")
    changeset = _held_changeset()
    client = _client_for(user_at(Tier.T2))

    response = client.post(reverse("moderation:approve", args=[changeset.pk]))

    assert response.status_code == HTTPStatus.FOUND
    issue.refresh_from_db()
    assert issue.desc == "A new description"
    # The approved change now shows what was saved.
    detail = client.get(reverse("moderation:detail", args=[changeset.pk]))
    assert detail.context["records"]


def test_a_stale_change_is_blocked(submit_issue_edit, issue, user_at):
    submit_issue_edit(issue, desc="A new description")
    edited = Issue.objects.get(pk=issue.pk)
    edited.title = "Edited meanwhile"
    edited.save()
    changeset = _held_changeset()

    with pytest.raises(ReviewError, match="edited since"):
        approve(changeset, user_at(Tier.T2))

    issue.refresh_from_db()
    assert issue.desc != "A new description"
    assert changeset.status == ChangeSet.Status.PENDING
    assert held.describe(changeset).problems


def test_a_bumped_modified_doesnt_make_a_change_stale(submit_issue_edit, issue, user_at):
    """comicsdb's signals bump ``modified`` when only related objects change (an issue
    saved in a series, an issue linked to a character), so it can't tell an edit.
    """
    submit_issue_edit(issue, desc="A new description")
    Issue.objects.filter(pk=issue.pk).update(modified=timezone.now())
    changeset = _held_changeset()

    assert not held.describe(changeset).problems
    approve(changeset, user_at(Tier.T2))

    issue.refresh_from_db()
    assert issue.desc == "A new description"


def test_a_held_series_edit_isnt_stale_once_an_issue_is_added(
    moderation_on, user_at, series, issue
):
    changeset = ChangeSet.objects.create(
        contributor=user_at(Tier.T1),
        content_type=ContentType.objects.get_for_model(Series),
        object_id=series.pk,
        mode=ChangeSet.Mode.HELD,
        handler_key="series.update",
        base_history_date=held.last_edited(Series, series.pk),
    )
    modified = Series.objects.get(pk=series.pk).modified

    Issue.objects.create(
        series=series,
        number="99",
        cover_date=issue.cover_date,
        edited_by=issue.edited_by,
        created_by=issue.created_by,
    )

    assert Series.objects.get(pk=series.pk).modified != modified
    assert not held.is_stale(changeset)


def test_an_edit_of_a_child_makes_a_change_stale(submit_issue_edit, issue, creator, user_at):
    submit_issue_edit(issue, desc="A new description")
    Credits.objects.create(issue=issue, creator=creator)
    changeset = _held_changeset()

    with pytest.raises(ReviewError, match="edited since"):
        approve(changeset, user_at(Tier.T2))


def test_a_change_to_a_deleted_object_is_blocked(submit_issue_edit, issue, user_at):
    submit_issue_edit(issue, desc="A new description")
    changeset = _held_changeset()
    Issue.objects.filter(pk=issue.pk).delete()

    with pytest.raises(ReviewError, match="has been deleted"):
        approve(changeset, user_at(Tier.T2))

    assert held.is_stale(changeset)
    assert held.describe(changeset).problems == [str(held.DELETED_MESSAGE)]


def test_a_change_that_no_longer_validates_is_blocked(submit_issue_edit, issue, user_at):
    submit_issue_edit(issue, desc="A new description")
    changeset = _held_changeset()
    changeset.payload["number"] = [""]
    changeset.save()

    with pytest.raises(ReviewError, match="no longer valid"):
        approve(changeset, user_at(Tier.T2))

    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.PENDING


def test_a_held_create(moderation_on, t0_client, t0_user, user_at):
    response = t0_client.post(
        reverse("publisher:create"),
        data={
            "name": "Image Comics",
            "country": "US",
            f"{PUBLISHER_CREATE_PREFIX}-TOTAL_FORMS": 0,
            f"{PUBLISHER_CREATE_PREFIX}-INITIAL_FORMS": 0,
        },
    )
    changeset = _held_changeset()
    assert response.url == reverse("moderation:detail", args=[changeset.pk])
    assert not Publisher.objects.filter(name="Image Comics").exists()
    assert changeset.object_id is None
    assert changeset.high_impact
    # The contributor can see their change.
    assert t0_client.get(response.url).status_code == HTTPStatus.OK

    approve(changeset, user_at(Tier.T3))

    publisher = Publisher.objects.get(name="Image Comics")
    assert changeset.object_id == publisher.pk
    assert publisher.created_by == t0_user
    assert publisher.history.get().history_user == t0_user


def test_a_variant_image_replays(
    media, submit_issue_edit, issue, user_at, django_capture_on_commit_callbacks
):
    submit_issue_edit(
        issue,
        files={"variants-0-image": _png()},
        **{
            "variants-TOTAL_FORMS": "1",
            "variants-INITIAL_FORMS": "0",
            "variants-0-name": "Virgin Cover",
        },
    )
    changeset = _held_changeset()
    [pending] = changeset.files.values()
    assert pending.startswith(f"{held.PENDING_DIR}/{changeset.pk}/")
    assert held.pending_storage().exists(pending)
    assert not Variant.objects.exists()

    with django_capture_on_commit_callbacks(execute=True):
        approve(changeset, user_at(Tier.T2))

    variant = Variant.objects.get(issue=issue)
    assert variant.name == "Virgin Cover"
    assert variant.image.storage.exists(variant.image.name)
    with variant.image.open("rb") as stored:
        assert Image.open(stored).size == (2, 2)
    assert not held.pending_storage().exists(pending)


# Rejecting and withdrawing.


@pytest.fixture
def held_with_image(media, submit_issue_edit, issue):
    submit_issue_edit(
        issue,
        files={"variants-0-image": _png()},
        **{
            "variants-TOTAL_FORMS": "1",
            "variants-INITIAL_FORMS": "0",
            "variants-0-name": "Virgin Cover",
        },
    )
    changeset = _held_changeset()
    [pending] = changeset.files.values()
    return changeset, pending


def test_reject_needs_a_comment(held_with_image, user_at):
    changeset, _pending = held_with_image

    with pytest.raises(ReviewError, match="Say why"):
        reject(changeset, user_at(Tier.T2), "  ")

    assert changeset.status == ChangeSet.Status.PENDING


def test_reject_costs_accuracy_and_cleans_up(
    held_with_image, t0_user, user_at, django_capture_on_commit_callbacks
):
    changeset, pending = held_with_image
    reviewer = user_at(Tier.T2)

    with django_capture_on_commit_callbacks(execute=True):
        reject(changeset, reviewer, "That isn't the cover.")

    assert changeset.status == ChangeSet.Status.REJECTED
    assert ReviewComment.objects.get(changeset=changeset).body == "That isn't the cover."
    event = ScoreEvent.objects.get(user=t0_user)
    assert event.reason == ScoreEvent.Reason.REJECTED
    assert get_profile(t0_user).accuracy == conf.get("ACCURACY_START") - conf.get(
        "PENALTY_REJECTED"
    )
    assert not held.pending_storage().exists(pending)
    assert not Variant.objects.exists()


def test_rejecting_a_stale_change_costs_nothing(submit_issue_edit, t0_user, issue, user_at):
    submit_issue_edit(issue, desc="A new description")
    edited = Issue.objects.get(pk=issue.pk)
    edited.title = "Edited meanwhile"
    edited.save()
    changeset = _held_changeset()

    reject(changeset, user_at(Tier.T2), "It has been edited since.")

    assert changeset.status == ChangeSet.Status.REJECTED
    assert not ScoreEvent.objects.exists()
    assert get_profile(t0_user).accuracy == conf.get("ACCURACY_START")


def test_rejecting_a_change_to_a_deleted_object_costs_nothing(
    submit_issue_edit, t0_user, issue, user_at
):
    submit_issue_edit(issue, desc="A new description")
    changeset = _held_changeset()
    Issue.objects.filter(pk=issue.pk).delete()

    reject(changeset, user_at(Tier.T2), "It has been deleted.")

    assert changeset.status == ChangeSet.Status.REJECTED
    assert not ScoreEvent.objects.exists()


def test_only_held_changes_can_be_rejected(moderation_on, issue, user_at):
    changeset = ChangeSet.objects.create(
        contributor=user_at(Tier.T1),
        content_type=ContentType.objects.get_for_model(Issue),
        object_id=issue.pk,
        mode=ChangeSet.Mode.LIVE,
    )

    with pytest.raises(ReviewError, match="Only held changes"):
        reject(changeset, user_at(Tier.T2), "No.")


def test_withdraw_cleans_up_without_a_penalty(
    held_with_image, t0_user, django_capture_on_commit_callbacks
):
    changeset, pending = held_with_image

    with django_capture_on_commit_callbacks(execute=True):
        withdraw(changeset, t0_user)

    assert changeset.status == ChangeSet.Status.WITHDRAWN
    assert not ScoreEvent.objects.exists()
    assert not held.pending_storage().exists(pending)


def test_only_the_contributor_can_withdraw(held_with_image, user_at):
    changeset, pending = held_with_image

    with pytest.raises(ReviewError, match="Only its contributor"):
        withdraw(changeset, user_at(Tier.T3))

    assert changeset.status == ChangeSet.Status.PENDING
    assert held.pending_storage().exists(pending)


def test_withdraw_through_the_view(submit_issue_edit, t0_client, issue):
    submit_issue_edit(issue, desc="First")
    changeset = _held_changeset()

    t0_client.post(reverse("moderation:withdraw", args=[changeset.pk]))

    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.WITHDRAWN
    # The object can be edited again.
    update_url = reverse("issue:update", kwargs={"slug": issue.slug})
    assert "moderation/change_pending.html" not in [
        t.name for t in t0_client.get(update_url).templates
    ]


def test_a_live_change_cant_be_withdrawn(moderation_on, issue, user_at):
    contributor = user_at(Tier.T1)
    changeset = ChangeSet.objects.create(
        contributor=contributor,
        content_type=ContentType.objects.get_for_model(Issue),
        object_id=issue.pk,
        mode=ChangeSet.Mode.LIVE,
    )

    with pytest.raises(ReviewError, match="Only held changes can be withdrawn"):
        withdraw(changeset, contributor)


# Edits saved while the contributor had the form open.


def _loaded_base(client, issue):
    """``held.BASE_FIELD``'s value in ``issue``'s edit form, as opened by ``client``."""
    page = client.get(reverse("issue:update", kwargs={"slug": issue.slug}))
    return page.context["form"][held.BASE_FIELD].value()


def test_the_base_is_when_the_form_was_opened(submit_issue_edit, t0_client, issue):
    base = _loaded_base(t0_client, issue)

    submit_issue_edit(issue, desc="A new description", **{held.BASE_FIELD: base})

    assert _held_changeset().base_history_date == issue.history.first().history_date


def test_an_edit_saved_while_the_form_was_open_refuses_the_change(
    submit_issue_edit, t0_client, issue
):
    base = _loaded_base(t0_client, issue)
    edited = Issue.objects.get(pk=issue.pk)
    edited.desc = "Edited meanwhile"
    edited.save()

    response = submit_issue_edit(issue, desc="A new description", **{held.BASE_FIELD: base})

    assert response.status_code == HTTPStatus.OK
    [error] = response.context["form"].non_field_errors()
    assert "edited this since you opened the form" in error
    assert not ChangeSet.objects.exists()


def test_a_forged_base_is_ignored(submit_issue_edit, issue):
    submit_issue_edit(issue, desc="A new description", **{held.BASE_FIELD: "forged"})

    # As if the form hadn't sent one: the base is when it was submitted.
    assert _held_changeset().base_history_date == issue.history.first().history_date


def test_an_unchanged_form_isnt_held(submit_issue_edit, issue):
    response = submit_issue_edit(issue)

    assert response.status_code == HTTPStatus.OK
    assert response.context["form"].non_field_errors() == ["You haven't changed anything."]
    assert not ChangeSet.objects.exists()


# Storing and showing.


def test_an_unrelated_integrity_error_isnt_reported_as_a_pending_change(
    submit_issue_edit, monkeypatch, issue
):
    def fail(*args, **kwargs):
        raise IntegrityError("something else")

    monkeypatch.setattr(ChangeSet.objects, "create", fail)

    with pytest.raises(IntegrityError):
        submit_issue_edit(issue, desc="A new description")


def test_showing_a_change_doesnt_read_its_files(held_with_image, monkeypatch):
    changeset, _pending = held_with_image

    def refuse(*args, **kwargs):
        raise AssertionError("A stored file was read.")

    monkeypatch.setattr(type(held.pending_storage()), "open", refuse)
    diff = held.describe(changeset)

    assert not diff.problems
    [variants] = [f for f in diff.formsets if f.rows]
    assert "cover.png" in [change.new for change in variants.rows[0].changes]


def test_array_values_are_shown_as_lists():
    field = SimpleArrayField(forms.CharField(), delimiter=";")

    assert held._display(field, ["Marvel Comics", "Timely"]) == "Marvel Comics, Timely"


# What the reviewer is shown.


def test_a_row_added_then_removed_isnt_shown(submit_issue_edit, issue, creator, writer):
    removed = {**_credit_fields(creator, writer), "credits-0-DELETE": "on"}
    submit_issue_edit(issue, desc="A new description", **removed)

    diff = held.describe(_held_changeset())

    assert not any(formset.rows for formset in diff.formsets)
    assert [change.label for change in diff.fields] == ["Description"]


def test_a_create_doesnt_show_unchecked_boxes(moderation_on, t0_client, issue):
    t0_client.post(reverse("issue:create"), data=issue_form_data(issue, number="2"))

    diff = held.describe(_held_changeset())

    assert diff.fields
    assert "False" not in [change.new for change in diff.fields]


def test_rejecting_a_change_that_no_longer_validates_costs_nothing(
    submit_issue_edit, t0_user, issue, user_at
):
    submit_issue_edit(issue, desc="A new description")
    changeset = _held_changeset()
    changeset.payload["number"] = [""]
    changeset.save()

    reject(changeset, user_at(Tier.T2), "It can't be applied.")

    assert changeset.status == ChangeSet.Status.REJECTED
    assert not ScoreEvent.objects.exists()


def test_rejecting_a_change_whose_upload_is_missing_costs_nothing(held_with_image, user_at):
    changeset, pending = held_with_image
    held.pending_storage().delete(pending)

    reject(changeset, user_at(Tier.T2), "Its cover is missing.")

    assert not ScoreEvent.objects.exists()


def test_a_rejection_with_a_deactivated_guideline_says_so(submit_issue_edit, issue, user_at):
    submit_issue_edit(issue, desc="A new description")
    changeset = _held_changeset()
    guideline = GuidelineIssue.objects.create(title="Cover date", url="/", active=False)

    response = _client_for(user_at(Tier.T2)).post(
        reverse("moderation:reject", args=[changeset.pk]), {"reject-guideline": guideline.pk}
    )

    [message] = [str(m) for m in get_messages(response.wsgi_request)]
    assert message.startswith("Guideline: ")
    assert "Say why" not in message
    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.PENDING


def test_problems_are_worded_for_who_reads_them(submit_issue_edit, t0_client, issue, user_at):
    submit_issue_edit(issue, desc="A new description")
    changeset = _held_changeset()
    edited = Issue.objects.get(pk=issue.pk)
    edited.desc = "Edited meanwhile"
    edited.save()
    url = reverse("moderation:detail", args=[changeset.pk])

    contributor_page = t0_client.get(url).content.decode()
    reviewer_page = _client_for(user_at(Tier.T2)).get(url).content.decode()

    assert str(held.STALE_MESSAGE).replace("'", "&#x27;") in contributor_page
    assert "You can withdraw it" in contributor_page
    assert "accuracy" not in contributor_page
    assert "won't cost them accuracy" in reviewer_page

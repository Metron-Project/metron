"""The review queue, changeset page and review actions."""

from datetime import timedelta
from http import HTTPStatus
from types import SimpleNamespace

import pytest
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.template.loader import render_to_string
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from comicsdb.models import Publisher
from moderation import review
from moderation.models import ChangeSet, Flag, GuidelineIssue, ReviewComment, Tier
from moderation.review import ReviewError
from moderation.templatetags.moderation_tags import field_label

HTMX = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture(autouse=True)
def _moderation_enabled(moderation_on):
    """The review pages exist only while moderation is on."""


@pytest.fixture
def make_changeset(user_at):
    def make(obj, contributor=None, **kwargs):
        return ChangeSet.objects.create(
            contributor=contributor or user_at(Tier.T1),
            content_type=ContentType.objects.get_for_model(obj),
            object_id=obj.pk,
            mode=kwargs.pop("mode", ChangeSet.Mode.LIVE),
            **kwargs,
        )

    return make


@pytest.fixture
def edited_issue(moderation_on, issue, website_request):
    """``issue`` with a pending live change by a T1 contributor."""
    issue.desc = "A wrong description"
    issue.save()
    return issue


@pytest.fixture
def changeset(edited_issue):
    return ChangeSet.objects.get(object_id=edited_issue.pk)


def _queue(client, **params):
    return client.get(reverse("moderation:queue"), params)


def test_queue_needs_login(client):
    response = _queue(client)
    assert response.status_code == HTTPStatus.FOUND
    assert reverse("login") in response.url


def test_queue_refused_below_reviewer_tier(auto_login_user, user_at):
    client, _user = auto_login_user(user_at(Tier.T1))
    assert _queue(client).status_code == HTTPStatus.FORBIDDEN


def test_queue_lists_reviewable_changes(auto_login_user, user_at, make_changeset, issue, publisher):
    client, reviewer = auto_login_user(user_at(Tier.T2))
    shown = make_changeset(issue)
    make_changeset(publisher, high_impact=True)  # Needs T3.
    make_changeset(issue, contributor=reviewer)  # Their own.
    make_changeset(issue, status=ChangeSet.Status.APPROVED)

    response = _queue(client)

    assert response.status_code == HTTPStatus.OK
    assert list(response.context["changesets"]) == [shown]


def test_queue_order(auto_login_user, user_at, make_changeset, issue, publisher):
    client, _reviewer = auto_login_user(user_at(Tier.T3))
    old = make_changeset(issue)
    ChangeSet.objects.filter(pk=old.pk).update(created_on=timezone.now() - timedelta(days=3))
    new = make_changeset(issue)
    high_impact = make_changeset(publisher, high_impact=True)
    held = make_changeset(issue, mode=ChangeSet.Mode.HELD)

    response = _queue(client)

    assert list(response.context["changesets"]) == [held, high_impact, old, new]


def test_queue_filters(auto_login_user, user_at, make_changeset, issue, publisher):
    client, _reviewer = auto_login_user(user_at(Tier.T3))
    contributor = user_at(Tier.T1, username="contributor")
    issue_change = make_changeset(issue, contributor=contributor)
    publisher_change = make_changeset(publisher, high_impact=True)
    ChangeSet.objects.filter(pk=publisher_change.pk).update(
        created_on=timezone.now() - timedelta(days=10)
    )

    def listed(**params):
        return set(_queue(client, **params).context["changesets"])

    assert listed(model="issue") == {issue_change}
    assert listed(contributor="Contributor") == {issue_change}
    assert listed(age="7") == {publisher_change}
    held_change = make_changeset(issue, mode=ChangeSet.Mode.HELD)
    assert listed(mode="held") == {held_change}
    assert listed(mode="live") == {issue_change, publisher_change}


def test_review_pages_missing_when_moderation_disabled(settings, auto_login_user, user_at):
    settings.MODERATION_ENABLED = False
    client, _user = auto_login_user(user_at(Tier.T3))
    assert _queue(client).status_code == HTTPStatus.NOT_FOUND


def test_detail_shows_net_diff(changeset, auto_login_user, user_at):
    client, _reviewer = auto_login_user(user_at(Tier.T2))

    response = client.get(reverse("moderation:detail", args=[changeset.pk]))

    assert response.status_code == HTTPStatus.OK
    assert response.context["can_review"]
    assert "A wrong description" in response.text
    assert response.context["points"] == 1


def test_detail_looks_up_the_viewers_tier_once(changeset, auto_login_user, user_at):
    """The page's checks (viewing, flagging, resolving each flag, the navbar's queue
    link) share one lookup of the viewer's tier.
    """
    review.approve(changeset, user_at(Tier.T2))
    reporter = user_at(Tier.T1)
    for target in Flag.Target:
        Flag.objects.create(changeset=changeset, target=target, reporter=reporter, reason="x")
    client, _resolver = auto_login_user(user_at(Tier.T3))

    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse("moderation:detail", args=[changeset.pk]))

    assert response.status_code == HTTPStatus.OK
    assert all(flag.resolvable for flag in response.context["flags"])
    profile_queries = [
        query for query in queries if 'FROM "moderation_contributorprofile"' in query["sql"]
    ]
    assert len(profile_queries) == 1


def test_detail_visible_to_contributor_only_read_only(changeset, client, test_password):
    client.login(username=changeset.contributor.username, password=test_password)

    response = client.get(reverse("moderation:detail", args=[changeset.pk]))

    assert response.status_code == HTTPStatus.OK
    assert not response.context["can_review"]


def test_detail_of_a_changeset_whose_model_is_gone(changeset, client, test_password):
    changeset.content_type = ContentType.objects.create(app_label="comicsdb", model="gone")
    changeset.save()
    client.login(username=changeset.contributor.username, password=test_password)

    response = client.get(reverse("moderation:detail", args=[changeset.pk]))

    assert response.status_code == HTTPStatus.OK
    assert response.context["records"] == []


def test_detail_of_an_approved_held_change_with_no_records(
    make_changeset, auto_login_user, user_at, publisher
):
    """E.g. its model's history was turned off: it was applied all the same."""
    changeset = make_changeset(
        publisher, mode=ChangeSet.Mode.HELD, status=ChangeSet.Status.APPROVED
    )
    client, _reviewer = auto_login_user(user_at(Tier.T3))

    response = client.get(reverse("moderation:detail", args=[changeset.pk]))

    assert response.status_code == HTTPStatus.OK
    assert "This held change was not applied." not in response.text
    assert "No changes to show." in response.text


def test_detail_refused_to_other_contributors(changeset, auto_login_user, user_at):
    client, _user = auto_login_user(user_at(Tier.T1))
    response = client.get(reverse("moderation:detail", args=[changeset.pk]))
    assert response.status_code == HTTPStatus.FORBIDDEN


def test_approve_with_htmx(changeset, auto_login_user, user_at):
    client, reviewer = auto_login_user(user_at(Tier.T2))

    response = client.post(
        reverse("moderation:approve", args=[changeset.pk]),
        {"seen_refs": len(changeset.history_refs)},
        **HTMX,
    )

    # Reloaded, like a held change's decision, with the result in the page's messages.
    assert response.headers["HX-Refresh"] == "true"
    page = client.get(reverse("moderation:detail", args=[changeset.pk]))
    assert "earned 1 point" in page.text
    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.APPROVED
    assert changeset.reviewer == reviewer


def test_revert_with_htmx_shows_its_warnings(
    changeset, edited_issue, auto_login_user, user_at, monkeypatch
):
    client, _reviewer = auto_login_user(user_at(Tier.T2))
    revert_changeset = review.revert_changeset

    def revert_with_a_warning(*args, **kwargs):
        return [*revert_changeset(*args, **kwargs), "Something was left as it was."]

    monkeypatch.setattr(review, "revert_changeset", revert_with_a_warning)

    response = client.post(
        reverse("moderation:revert", args=[changeset.pk]),
        {"seen_refs": len(changeset.history_refs)},
        **HTMX,
    )

    assert response.headers["HX-Refresh"] == "true"
    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.REVERTED
    page = client.get(reverse("moderation:detail", args=[changeset.pk]))
    assert "Reverted." in page.text
    assert "Something was left as it was." in page.text


def test_revert_without_htmx(changeset, edited_issue, auto_login_user, user_at):
    client, _reviewer = auto_login_user(user_at(Tier.T2))

    response = client.post(
        reverse("moderation:revert", args=[changeset.pk]),
        {"seen_refs": len(changeset.history_refs)},
    )

    assert response.status_code == HTTPStatus.FOUND
    assert response.url == reverse("moderation:detail", args=[changeset.pk])
    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.REVERTED
    edited_issue.refresh_from_db()
    assert edited_issue.desc == ""


def test_stale_htmx_decision_reloads_the_page(changeset, edited_issue, auto_login_user, user_at):
    client, _reviewer = auto_login_user(user_at(Tier.T2))
    seen = len(changeset.history_refs)
    changeset.history_refs.append(["comicsdb.historicalissue", 0])  # A newer edit.
    changeset.save()

    response = client.post(
        reverse("moderation:approve", args=[changeset.pk]), {"seen_refs": seen}, **HTMX
    )

    assert response.headers["HX-Refresh"] == "true"
    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.PENDING


def test_refused_htmx_action_shows_current_status(changeset, auto_login_user, user_at):
    client, _reviewer = auto_login_user(user_at(Tier.T2))
    url = reverse("moderation:approve", args=[changeset.pk])
    client.post(url, {"seen_refs": len(changeset.history_refs)}, **HTMX)

    # A second click, e.g. from a page loaded before the first decision.
    response = client.post(url, {"seen_refs": len(changeset.history_refs)}, **HTMX)

    assert "already been reviewed" in response.text
    assert not response.context["can_review"]
    assert response.context["changeset"].status == ChangeSet.Status.APPROVED


def test_refused_action_reports_why(changeset, client, test_password):
    client.login(username=changeset.contributor.username, password=test_password)

    response = client.post(reverse("moderation:approve", args=[changeset.pk]), **HTMX)

    assert "You can&#x27;t review this change." in response.text
    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.PENDING


def test_comment_with_htmx(changeset, auto_login_user, user_at):
    client, reviewer = auto_login_user(user_at(Tier.T2))
    guideline = GuidelineIssue.objects.create(title="Cover date", url="/wiki/cover-date/")

    response = client.post(
        reverse("moderation:comment", args=[changeset.pk]),
        {"body": "See the guideline.", "guideline": guideline.pk},
        **HTMX,
    )

    assert response.status_code == HTTPStatus.OK
    comment = ReviewComment.objects.get(changeset=changeset)
    assert (comment.author, comment.body, comment.guideline) == (
        reviewer,
        "See the guideline.",
        guideline,
    )
    assert "See the guideline." in response.text


def test_empty_comment_refused(changeset, auto_login_user, user_at):
    client, _reviewer = auto_login_user(user_at(Tier.T2))

    response = client.post(
        reverse("moderation:comment", args=[changeset.pk]), {"body": " "}, **HTMX
    )

    assert "Write a comment or pick a guideline." in response.text
    assert not ReviewComment.objects.exists()


def test_comment_field_error_shown_with_htmx(changeset, auto_login_user, user_at):
    client, _reviewer = auto_login_user(user_at(Tier.T2))
    # Deactivated after the reviewer loaded the page.
    guideline = GuidelineIssue.objects.create(title="Cover date", url="/", active=False)

    response = client.post(
        reverse("moderation:comment", args=[changeset.pk]),
        {"body": "", "guideline": guideline.pk},
        **HTMX,
    )

    assert "Guideline: " in response.text
    assert not ReviewComment.objects.exists()


def test_comment_field_error_reported_without_htmx(changeset, auto_login_user, user_at):
    client, _reviewer = auto_login_user(user_at(Tier.T2))
    # Deactivated after the reviewer loaded the page.
    guideline = GuidelineIssue.objects.create(title="Cover date", url="/", active=False)

    response = client.post(
        reverse("moderation:comment", args=[changeset.pk]),
        {"body": "", "guideline": guideline.pk},
        follow=True,
    )

    messages = [str(message) for message in response.context["messages"]]
    assert any(message.startswith("Guideline: ") for message in messages)
    assert not ReviewComment.objects.exists()


@pytest.mark.parametrize(
    ("tier", "shown"),
    [(Tier.T1, False), (Tier.T2, True)],
)
def test_navbar_link(moderation_on, auto_login_user, user_at, make_changeset, issue, tier, shown):
    client, _user = auto_login_user(user_at(tier))
    make_changeset(issue)

    response = client.get(reverse("home"))

    assert ("Review queue" in response.text) is shown
    if shown:
        assert response.context["review_queue"].count == 1


def test_navbar_link_hidden_when_moderation_disabled(settings, auto_login_user, user_at):
    settings.MODERATION_ENABLED = False
    client, _user = auto_login_user(user_at(Tier.T3))
    assert "Review queue" not in client.get(reverse("home")).text


def test_queue_survives_deleted_object(auto_login_user, user_at, make_changeset, create_user):
    client, _reviewer = auto_login_user(user_at(Tier.T3))
    user = create_user()
    publisher = Publisher.objects.create(name="Gone", slug="gone", edited_by=user, created_by=user)
    make_changeset(publisher, high_impact=True)
    publisher.delete()

    response = _queue(client)

    assert response.status_code == HTTPStatus.OK
    assert "(deleted)" in response.text


def test_empty_values_are_labelled(changeset, auto_login_user, user_at):
    client, _reviewer = auto_login_user(user_at(Tier.T2))

    response = client.get(reverse("moderation:detail", args=[changeset.pk]))

    assert "&lt;empty&gt;" in response.text  # The description was empty before.


def test_queue_skips_changesets_of_unknown_models(auto_login_user, user_at, make_changeset, issue):
    client, _reviewer = auto_login_user(user_at(Tier.T3))
    shown = make_changeset(issue)
    stale = make_changeset(issue)
    ChangeSet.objects.filter(pk=stale.pk).update(
        content_type=ContentType.objects.create(app_label="comicsdb", model="removed")
    )

    assert list(_queue(client).context["changesets"]) == [shown]


def test_refused_htmx_action_keeps_what_the_reviewer_saw(
    changeset, auto_login_user, user_at, monkeypatch
):
    client, _reviewer = auto_login_user(user_at(Tier.T2))
    seen = len(changeset.history_refs)

    def refuse_after_a_new_edit(changeset, *args, **kwargs):
        # The contributor edits again just as the revert is refused.
        ChangeSet.objects.filter(pk=changeset.pk).update(
            history_refs=[*changeset.history_refs, ["comicsdb.historicalissue", 0]]
        )
        raise ReviewError("Refused.")

    monkeypatch.setattr(review, "revert_changeset", refuse_after_a_new_edit)

    response = client.post(
        reverse("moderation:revert", args=[changeset.pk]), {"seen_refs": seen}, **HTMX
    )

    assert response.context["seen_refs"] == seen


@pytest.mark.parametrize("posted", [{}, {"seen_refs": "not a number"}])
def test_decision_without_what_the_reviewer_saw_reloads(
    changeset, auto_login_user, user_at, posted
):
    client, _reviewer = auto_login_user(user_at(Tier.T2))

    response = client.post(reverse("moderation:approve", args=[changeset.pk]), posted, **HTMX)

    assert response.headers["HX-Refresh"] == "true"
    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.PENDING


def test_decided_changeset_shows_no_later_conflict(
    changeset, edited_issue, auto_login_user, user_at, create_user
):
    client, _reviewer = auto_login_user(user_at(Tier.T2))
    client.post(
        reverse("moderation:approve", args=[changeset.pk]),
        {"seen_refs": len(changeset.history_refs)},
    )
    # Someone edits the same field after the decision.
    edited_issue._history_user = create_user(is_superuser=True)
    edited_issue.desc = "Changed after the review"
    edited_issue.save()

    response = client.get(reverse("moderation:detail", args=[changeset.pk]))

    assert "Changed since by another edit" not in response.text


def test_queue_empty_state(auto_login_user, user_at):
    client, _user = auto_login_user(user_at(Tier.T2))
    response = _queue(client)
    assert "The queue is empty" in response.content.decode()
    filtered = client.get(reverse("moderation:queue"), {"mode": "held"})
    assert "No changes match these filters." in filtered.content.decode()
    blank = client.get(reverse("moderation:queue"), {"mode": "", "model": "", "contributor": ""})
    assert "The queue is empty" in blank.content.decode()


def test_detail_has_breadcrumb_and_labelled_fields(changeset, auto_login_user, user_at):
    client, _reviewer = auto_login_user(user_at(Tier.T2))
    html = client.get(reverse("moderation:detail", args=[changeset.pk])).content.decode()
    assert 'class="breadcrumb"' in html
    assert reverse("moderation:queue") in html


def test_status_tag_colours_are_shared(changeset, auto_login_user, user_at):
    for status, colour in (
        ("approved", "is-success"),
        ("rejected", "is-danger"),
        ("reverted", "is-danger"),
        ("withdrawn", "is-dark"),
        ("pending", "is-warning"),
    ):
        changeset.status = status
        assert colour in render_to_string(
            "moderation/partials/status_tag.html", {"changeset": changeset}
        )


def test_field_label_uses_verbose_name():
    record = SimpleNamespace(instance_type=Publisher)
    assert field_label(record, "cv_id") == "Comic Vine ID"
    assert field_label(record, "founded") == "Year Founded"
    assert field_label(record, "no_such_field") == "No such field"

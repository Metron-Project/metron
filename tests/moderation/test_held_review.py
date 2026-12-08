"""Held changes (#711): approving, rejecting and withdrawing them, and telling a stale
one.
"""

from http import HTTPStatus

import pytest
from django.contrib.contenttypes.models import ContentType
from django.contrib.messages import get_messages
from django.db import DatabaseError, IntegrityError, connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from comicsdb.models import Credits, Issue, Publisher, Series, Variant
from comicsdb.views.mixins import FormsetEditMixin
from moderation import conf, held, scoring
from moderation.models import ChangeSet, GuidelineIssue, ReviewComment, ScoreEvent, Tier
from moderation.review import ReviewError, approve, reject, withdraw
from moderation.services import get_profile
from tests.moderation.helpers import client_for, credit_fields, held_changeset, png

PUBLISHER_CREATE_PREFIX = "comicsdb-attribution-content_type-object_id"


def test_held_changes_are_reviewable_in_the_queue(submit_issue_edit, issue, user_at):
    submit_issue_edit(issue, desc="First")
    client = client_for(user_at(Tier.T2))

    queue = client.get(reverse("moderation:queue"), {"mode": "held"})
    detail = client.get(reverse("moderation:detail", args=[held_changeset().pk]))

    assert list(queue.context["changesets"]) == [held_changeset()]
    assert detail.context["can_review"]
    assert detail.context["held_diff"].fields


def test_approving_applies_the_change_as_the_contributor(
    submit_issue_edit, t0_user, issue, creator, writer, user_at
):
    submit_issue_edit(issue, desc="A new description", **credit_fields(creator, writer))
    changeset = held_changeset()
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
    changeset = held_changeset()
    client = client_for(user_at(Tier.T2))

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
    changeset = held_changeset()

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
    changeset = held_changeset()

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
    changeset = held_changeset()

    with pytest.raises(ReviewError, match="edited since"):
        approve(changeset, user_at(Tier.T2))


def test_a_change_to_a_deleted_object_is_blocked(submit_issue_edit, issue, user_at):
    submit_issue_edit(issue, desc="A new description")
    changeset = held_changeset()
    Issue.objects.filter(pk=issue.pk).delete()

    with pytest.raises(ReviewError, match="has been deleted"):
        approve(changeset, user_at(Tier.T2))

    assert held.is_stale(changeset)
    assert held.describe(changeset).problems == [str(held.DELETED_MESSAGE)]


def test_a_change_that_no_longer_validates_is_blocked(submit_issue_edit, issue, user_at):
    submit_issue_edit(issue, desc="A new description")
    changeset = held_changeset()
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
    changeset = held_changeset()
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
        files={"variants-0-image": png()},
        **{
            "variants-TOTAL_FORMS": "1",
            "variants-INITIAL_FORMS": "0",
            "variants-0-name": "Virgin Cover",
        },
    )
    changeset = held_changeset()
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
    changeset = held_changeset()

    reject(changeset, user_at(Tier.T2), "It has been edited since.")

    assert changeset.status == ChangeSet.Status.REJECTED
    assert not ScoreEvent.objects.exists()
    assert get_profile(t0_user).accuracy == conf.get("ACCURACY_START")


def test_rejecting_a_change_to_a_deleted_object_costs_nothing(
    submit_issue_edit, t0_user, issue, user_at
):
    submit_issue_edit(issue, desc="A new description")
    changeset = held_changeset()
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
    changeset = held_changeset()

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


def test_rejecting_a_change_that_no_longer_validates_costs_nothing(
    submit_issue_edit, t0_user, issue, user_at
):
    submit_issue_edit(issue, desc="A new description")
    changeset = held_changeset()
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
    changeset = held_changeset()
    guideline = GuidelineIssue.objects.create(title="Cover date", url="/", active=False)

    response = client_for(user_at(Tier.T2)).post(
        reverse("moderation:reject", args=[changeset.pk]), {"reject-guideline": guideline.pk}
    )

    [message] = [str(m) for m in get_messages(response.wsgi_request)]
    assert message.startswith("Guideline: ")
    assert "Say why" not in message
    changeset.refresh_from_db()
    assert changeset.status == ChangeSet.Status.PENDING


def test_deleting_a_changeset_deletes_its_uploads(
    held_with_image, django_capture_on_commit_callbacks
):
    changeset, pending = held_with_image

    with django_capture_on_commit_callbacks(execute=True):
        changeset.delete()

    assert not held.pending_storage().exists(pending)


def test_approving_locks_the_objects_children_before_the_changeset(
    submit_issue_edit, issue, creator, writer, user_at
):
    """The API writes credits and variants on their own, without the issue's row."""
    Credits.objects.create(issue=issue, creator=creator)
    submit_issue_edit(issue, desc="A new description")
    changeset = held_changeset()

    with CaptureQueriesContext(connection) as queries:
        approve(changeset, user_at(Tier.T2))

    locks = [q["sql"] for q in queries.captured_queries if "FOR UPDATE" in q["sql"]]
    credits_lock = next(i for i, sql in enumerate(locks) if '"comicsdb_credits"' in sql)
    changeset_lock = next(i for i, sql in enumerate(locks) if '"moderation_changeset"' in sql)
    assert credits_lock < changeset_lock


def test_rejecting_locks_the_objects_children_before_the_changeset(
    submit_issue_edit, issue, creator, user_at
):
    """So what describe finds, which decides the penalty, can't change while it looks."""
    Credits.objects.create(issue=issue, creator=creator)
    submit_issue_edit(issue, desc="A new description")
    changeset = held_changeset()

    with CaptureQueriesContext(connection) as queries:
        reject(changeset, user_at(Tier.T2), "No.")

    locks = [q["sql"] for q in queries.captured_queries if "FOR UPDATE" in q["sql"]]
    credits_lock = next(i for i, sql in enumerate(locks) if '"comicsdb_credits"' in sql)
    changeset_lock = next(i for i, sql in enumerate(locks) if '"moderation_changeset"' in sql)
    assert credits_lock < changeset_lock


def _stored_variant_images(media):
    return [path for path in (media / "variants").rglob("*") if path.is_file()]


def test_a_failed_approval_deletes_the_uploads_it_stored(
    held_with_image, media, user_at, monkeypatch
):
    changeset, _pending = held_with_image

    def fail(*args, **kwargs):
        raise DatabaseError("The approval fails after the replay.")

    monkeypatch.setattr(scoring, "award_points", fail)

    with pytest.raises(DatabaseError):
        approve(changeset, user_at(Tier.T2))

    assert not Variant.objects.exists()
    assert not _stored_variant_images(media)


def test_a_failed_replay_deletes_the_uploads_it_stored(
    held_with_image, media, user_at, monkeypatch
):
    changeset, _pending = held_with_image
    save_forms = FormsetEditMixin.save_forms

    def clash(self, *args, **kwargs):
        save_forms(self, *args, **kwargs)
        raise IntegrityError("A clash with data saved since.")

    monkeypatch.setattr(FormsetEditMixin, "save_forms", clash)

    with pytest.raises(ReviewError, match="clashes"):
        approve(changeset, user_at(Tier.T2))

    assert not Variant.objects.exists()
    assert not _stored_variant_images(media)


def test_a_refused_rejection_keeps_what_the_reviewer_wrote(submit_issue_edit, issue, user_at):
    submit_issue_edit(issue, desc="A new description")
    changeset = held_changeset()
    guideline = GuidelineIssue.objects.create(title="Cover date", url="/", active=False)

    response = client_for(user_at(Tier.T2)).post(
        reverse("moderation:reject", args=[changeset.pk]),
        {"reject-guideline": guideline.pk, "reject-body": "A long explanation."},
        HTTP_HX_REQUEST="true",
    )

    assert "A long explanation." in response.content.decode()

"""Live (post-moderated) changes are collected into changesets for review."""

import pytest
from django.contrib.contenttypes.models import ContentType
from django.contrib.sessions.models import Session
from django.db import IntegrityError, connection, transaction
from django.db.models import F, JSONField, QuerySet, Value
from django.db.models.deletion import Collector
from django.db.models.signals import pre_delete
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from simple_history.models import HistoricalRecords

from comicsdb.models import Character, Creator, Credits, Genre, Issue, Series
from comicsdb.services import copy_credits
from moderation import live, permissions
from moderation.context import suppress_changesets
from moderation.live import is_reviewed_edit
from moderation.models import ChangeSet, Tier


def _issue_changesets(issue):
    return ChangeSet.objects.filter(
        content_type=ContentType.objects.get_for_model(Issue), object_id=issue.pk
    )


@pytest.fixture
def t1_client(auto_login_user, user_at):
    """A logged-in T1 contributor, whose edits go live and are reviewed afterwards."""
    return auto_login_user(user_at(Tier.T1))


def test_live_changes_batched_into_one_changeset(
    moderation_on, t1_client, edit_issue, issue, creator, writer, character
):
    _client, user = t1_client
    edit_issue(issue, desc="First edit")
    edit_issue(
        issue,
        characters=[character.pk],
        **{
            "credits-TOTAL_FORMS": "1",
            "credits-0-creator": creator.pk,
            "credits-0-role": [writer.pk],
        },
    )

    changeset = _issue_changesets(issue).get()
    assert changeset.contributor == user
    assert changeset.mode == ChangeSet.Mode.LIVE
    assert changeset.status == ChangeSet.Status.PENDING
    assert not changeset.high_impact
    labels = {label for label, _id in changeset.history_refs}
    assert labels == {"comicsdb.historicalissue", "comicsdb.historicalcredits"}
    first = issue.history.order_by("history_id").filter(history_user=user).first()
    assert changeset.base_date == first.history_date


def test_a_new_changeset_after_review(moderation_on, t1_client, edit_issue, issue):
    edit_issue(issue, desc="First edit")
    _issue_changesets(issue).update(status=ChangeSet.Status.APPROVED)
    edit_issue(issue, desc="Second edit")

    assert _issue_changesets(issue).count() == 2
    assert _issue_changesets(issue).filter(status=ChangeSet.Status.PENDING).count() == 1


def test_each_contributor_gets_their_own_changeset(
    moderation_on, client, test_password, user_at, edit_issue, issue
):
    for title in ("One", "Two"):
        client.login(username=user_at(Tier.T1).username, password=test_password)
        edit_issue(issue, desc=title)

    assert _issue_changesets(issue).count() == 2


@pytest.mark.parametrize("tier", [Tier.T2, Tier.T3])
def test_trusted_users_create_no_changeset(
    moderation_on, auto_login_user, user_at, edit_issue, issue, tier
):
    auto_login_user(user_at(tier))
    edit_issue(issue, desc="Trusted edit")
    assert not ChangeSet.objects.exists()


def test_superusers_create_no_changeset(
    moderation_on, auto_login_user, create_user, edit_issue, issue
):
    auto_login_user(create_user(is_superuser=True))
    edit_issue(issue, desc="Admin edit")
    assert not ChangeSet.objects.exists()


def test_no_changeset_when_moderation_disabled(t1_client, edit_issue, issue):
    edit_issue(issue, desc="Edit")
    assert not ChangeSet.objects.exists()


def test_api_writes_create_no_changeset(moderation_on, api_client_with_staff_credentials, issue):
    resp = api_client_with_staff_credentials.patch(
        reverse("api:issue-detail", kwargs={"pk": issue.pk}), {"title": "From the API"}
    )
    assert resp.status_code == status.HTTP_200_OK
    assert issue.history.filter(history_type="~").exists()
    assert not ChangeSet.objects.exists()


def test_writes_outside_a_request_create_no_changeset(moderation_on, user_at, issue):
    issue._history_user = user_at(Tier.T1)
    issue.title = "From a management command"
    issue.save()
    assert not ChangeSet.objects.exists()


def test_suppressed_writes_create_no_changeset(moderation_on, issue, website_request):
    with suppress_changesets():
        issue.title = "Replayed"
        issue.save()
    assert not ChangeSet.objects.exists()

    issue.title = "Not replayed"
    issue.save()
    assert ChangeSet.objects.count() == 1


def test_attribution_maps_to_its_object(moderation_on, character, website_request):
    attribution = character.attribution.create(url="https://en.wikipedia.org/wiki/Superman")

    changeset = ChangeSet.objects.get()
    assert changeset.content_object == character
    assert changeset.history_refs == [
        ["comicsdb.historicalattribution", attribution.history.get().history_id]
    ]


def test_reprint_other_side_is_not_queued_separately(
    moderation_on, issue, series, create_user, website_request
):
    user = create_user()
    other = Issue.objects.create(
        series=series, number="2", cover_date=issue.cover_date, edited_by=user, created_by=user
    )
    ChangeSet.objects.all().delete()  # Creating ``other`` was queued.
    issue.reprints.add(other)

    # Recorded on both issues, in the edited issue's changeset.
    changeset = ChangeSet.objects.get()
    assert changeset.object_id == issue.pk
    other_record = other.history.filter(history_type="~").get()
    assert ["comicsdb.historicalissue", other_record.history_id] in changeset.history_refs


def test_cascaded_deletions_go_with_the_deleted_root(
    moderation_on, issue, creator, writer, website_request
):
    credit = Credits.objects.create(issue=issue, creator=creator)
    credit.role.add(writer)
    ChangeSet.objects.all().delete()
    creator_pk = creator.pk

    creator.delete()

    changeset = ChangeSet.objects.get()
    assert changeset.content_object is None
    assert changeset.object_id == creator_pk
    assert changeset.content_type.model == "creator"
    labels = sorted(label for label, _id in changeset.history_refs)
    assert labels == ["comicsdb.historicalcreator", "comicsdb.historicalcredits"]


def test_a_deleted_series_issues_go_with_the_series(
    moderation_on, series, issue, creator, writer, create_user, website_request
):
    user = create_user()
    Credits.objects.create(issue=issue, creator=creator).role.add(writer)
    other = Issue.objects.create(
        series=series, number="2", cover_date=issue.cover_date, edited_by=user, created_by=user
    )
    ChangeSet.objects.all().delete()
    series_pk = series.pk

    series.delete()

    # One changeset for the whole delete, reviewed as a Series change.
    changeset = ChangeSet.objects.get()
    assert (changeset.content_type.model, changeset.object_id) == ("series", series_pk)
    assert changeset.high_impact
    refs = {(label, history_id) for label, history_id in changeset.history_refs}
    for deleted in (issue, other):
        record = Issue.history.get(id=deleted.pk, history_type="-")
        assert ("comicsdb.historicalissue", record.history_id) in refs
    assert any(label == "comicsdb.historicalcredits" for label, _id in refs)


def test_a_cascaded_issues_links_elsewhere_go_with_the_series(
    moderation_on, series, publisher, single_issue_type, issue, create_user, website_request
):
    user = create_user()
    del HistoricalRecords.context.request
    elsewhere = Series.objects.create(
        name="Elsewhere",
        slug="elsewhere",
        publisher=publisher,
        volume="1",
        year_began=2010,
        series_type=single_issue_type,
        status=Series.Status.COMPLETED,
        edited_by=user,
        created_by=user,
    )
    reprinted = Issue.objects.create(
        series=elsewhere, number="1", cover_date=issue.cover_date, edited_by=user, created_by=user
    )
    issue.reprints.add(reprinted)
    HistoricalRecords.context.request = website_request

    series.delete()

    # The unlink recorded on the issue elsewhere is part of the series' changeset too.
    changeset = ChangeSet.objects.get()
    assert changeset.content_type.model == "series"
    unlinked = reprinted.history.latest()
    assert ["comicsdb.historicalissue", unlinked.history_id] in changeset.history_refs


def test_a_queryset_delete_gives_each_object_its_changeset(
    moderation_on, series, issue, create_user, website_request
):
    user = create_user()
    other = Issue.objects.create(
        series=series, number="2", cover_date=issue.cover_date, edited_by=user, created_by=user
    )
    ChangeSet.objects.all().delete()

    Issue.objects.filter(pk__in=[issue.pk, other.pk]).delete()

    assert set(ChangeSet.objects.values_list("content_type__model", "object_id")) == {
        ("issue", issue.pk),
        ("issue", other.pk),
    }


@pytest.mark.parametrize(
    ("tier", "model_fixture"),
    [(Tier.T0, "issue"), (Tier.T3, "publisher"), (Tier.T1, "series")],
)
def test_held_edits_saved_outside_the_edit_forms_are_queued_as_live(
    moderation_on, rf, user_at, request, tier, model_fixture
):
    """The edit forms hold T0 edits, and Publisher, Series and Imprint edits, but a save
    in held mode made elsewhere on the website (the Django admin) goes live, so it is
    reviewed like a live one.
    """
    obj = request.getfixturevalue(model_fixture)
    web_request = rf.post("/")
    web_request.user = user_at(tier)
    HistoricalRecords.context.request = web_request
    try:
        obj.desc = "Edited"
        obj.save()
    finally:
        del HistoricalRecords.context.request
    changeset = ChangeSet.objects.get()
    assert changeset.mode == ChangeSet.Mode.LIVE
    assert changeset.contributor == web_request.user
    assert changeset.high_impact == (model_fixture != "issue")


@pytest.mark.parametrize(
    ("tier", "model_fixture"),
    [(Tier.T0, "issue"), (Tier.T3, "publisher"), (Tier.T1, "series")],
)
def test_held_deletes_are_queued_as_live(moderation_on, rf, user_at, request, tier, model_fixture):
    """A delete can't be held, so a delete in held mode is reviewed after it goes live."""
    obj = request.getfixturevalue(model_fixture)
    pk = obj.pk
    web_request = rf.post("/")
    web_request.user = user_at(tier)
    HistoricalRecords.context.request = web_request
    try:
        obj.delete()
    finally:
        del HistoricalRecords.context.request
    changeset = ChangeSet.objects.get(object_id=pk, content_type__model=model_fixture)
    assert changeset.mode == ChangeSet.Mode.LIVE
    assert changeset.contributor == web_request.user
    assert changeset.high_impact == (model_fixture != "issue")


def test_files_are_kept_for_a_reviewed_edit(issue, website_request):
    assert is_reviewed_edit(issue)


def test_files_are_not_kept_when_the_edit_is_recorded_under_a_trusted_user(
    issue, user_at, website_request
):
    issue._history_user = user_at(Tier.T2)

    assert not is_reviewed_edit(issue)


def test_files_are_not_kept_when_the_save_writes_no_history(issue, website_request):
    issue.skip_history_when_saving = True

    assert not is_reviewed_edit(issue)


def test_copied_credits_are_queued(moderation_on, issue, creator, writer, website_request):
    source = Credits.objects.create(issue=issue, creator=creator)
    source.role.add(writer)
    ChangeSet.objects.all().delete()
    target = Issue.objects.create(
        series=issue.series,
        number="2",
        cover_date=issue.cover_date,
        edited_by=website_request.user,
        created_by=website_request.user,
    )
    ChangeSet.objects.all().delete()

    copy_credits(target, [source], website_request.user, change_reason="Copied")

    changeset = _issue_changesets(target).get()
    assert ["comicsdb.historicalcredits", target.credits_set.get().history.get().history_id] in (
        changeset.history_refs
    )


def test_models_outside_review_are_not_queued(moderation_on, website_request):
    genre = Genre.objects.create(name="Horror")

    assert genre.history.exists()
    assert not ChangeSet.objects.exists()


def _issues(series, user, count, start=10):
    return [
        Issue.objects.create(
            series=series,
            number=str(number),
            cover_date="2020-01-01",
            edited_by=user,
            created_by=user,
        )
        for number in range(start, start + count)
    ]


def test_queryset_delete_files_each_issues_cascade_under_it(
    moderation_on, series, creator, create_user, website_request
):
    user = create_user()
    del HistoricalRecords.context.request  # Setting up isn't part of the change.
    first, second = _issues(series, user, 2)
    issue_credits = {
        issue.pk: Credits.objects.create(issue=issue, creator=creator) for issue in (first, second)
    }
    HistoricalRecords.context.request = website_request

    Issue.objects.filter(pk__in=[first.pk, second.pk]).delete()

    for issue_pk, credit in issue_credits.items():
        changeset = ChangeSet.objects.get(content_type__model="issue", object_id=issue_pk)
        credit_ids = {
            history_id
            for label, history_id in changeset.history_refs
            if label == "comicsdb.historicalcredits"
        }
        assert credit_ids == {Credits.history.get(id=credit.pk, history_type="-").history_id}


def test_large_delete_writes_its_changeset_once(
    moderation_on, series, character, create_user, website_request
):
    user = create_user()
    del HistoricalRecords.context.request
    issues = _issues(series, user, 20)
    for issue in issues:
        issue.characters.add(character)
    HistoricalRecords.context.request = website_request

    with CaptureQueriesContext(connection) as queries:
        character.delete()

    updates = [q for q in queries if q["sql"].startswith('UPDATE "moderation_changeset"')]
    assert len(updates) == 1
    changeset = ChangeSet.objects.get(content_type__model="character")
    issue_refs = [ref for ref in changeset.history_refs if ref[0] == "comicsdb.historicalissue"]
    assert len(issue_refs) == len(issues)


def test_unreviewed_models_keep_bulk_deletes(db):
    """Delete receivers only on the reviewed models, so other models' rows are still
    deleted in one query (Collector.can_fast_delete)."""
    assert Collector(using="default").can_fast_delete(Session.objects.all())


def test_a_failed_delete_does_not_hold_back_later_edits(
    moderation_on, issue, character, website_request
):
    def fail(**kwargs):
        raise RuntimeError("Delete failed")

    pre_delete.connect(fail, sender=Character, dispatch_uid="test_fail_delete")
    try:
        with pytest.raises(RuntimeError), transaction.atomic():
            character.delete()
    finally:
        pre_delete.disconnect(sender=Character, dispatch_uid="test_fail_delete")

    issue.desc = "Edited after the failed delete"
    issue.save()

    assert _issue_changesets(issue).exists()


def test_copied_credits_write_the_changeset_once(
    moderation_on, issue, creator, writer, create_user, website_request
):
    user = create_user()
    del HistoricalRecords.context.request
    sources = [
        Credits.objects.create(
            issue=issue,
            creator=Creator.objects.create(
                name=f"Creator {n}", slug=f"creator-{n}", edited_by=user, created_by=user
            ),
        )
        for n in range(5)
    ]
    target = _issues(issue.series, user, 1)[0]
    HistoricalRecords.context.request = website_request

    with CaptureQueriesContext(connection) as queries:
        copy_credits(target, sources, website_request.user, change_reason="Copied")

    updates = [q for q in queries if q["sql"].startswith('UPDATE "moderation_changeset"')]
    # One for the issue's own save, one for all the credits: not one per credit.
    assert len(updates) == 2
    labels = [label for label, _id in _issue_changesets(target).get().history_refs]
    assert labels.count("comicsdb.historicalcredits") == len(sources)


def test_refs_are_appended_in_order(issue, user_at):
    user = user_at(Tier.T1)

    live._append(user, Issue, issue.pk, timezone.now(), [["comicsdb.historicalissue", 1]])
    live._append(user, Issue, issue.pk, timezone.now(), [["comicsdb.historicalcredits", 2]])

    (changeset,) = _issue_changesets(issue)
    assert changeset.history_refs == [
        ["comicsdb.historicalissue", 1],
        ["comicsdb.historicalcredits", 2],
    ]


def test_refs_go_to_a_changeset_another_request_opened_meanwhile(issue, user_at, monkeypatch):
    """The changeset is opened by another request between this one finding none to
    append to and opening its own: the refs are appended to that one.
    """
    user = user_at(Tier.T1)
    live._append(user, Issue, issue.pk, timezone.now(), [["comicsdb.historicalissue", 1]])
    update = QuerySet.update
    calls = []

    def first_finds_none(queryset, **kwargs):
        calls.append(kwargs)
        return 0 if len(calls) == 1 else update(queryset, **kwargs)

    monkeypatch.setattr(QuerySet, "update", first_finds_none)
    live._append(user, Issue, issue.pk, timezone.now(), [["comicsdb.historicalissue", 2]])

    assert len(calls) == 2
    (changeset,) = _issue_changesets(issue)
    assert changeset.history_refs == [
        ["comicsdb.historicalissue", 1],
        ["comicsdb.historicalissue", 2],
    ]


def test_refs_are_not_dropped_when_opening_a_changeset_fails(issue, user_at, monkeypatch):
    """Only the open-changeset race is retried: any other integrity error is raised, so
    the edit can't go live without being queued.
    """
    user = user_at(Tier.T1)

    def failing_create(**kwargs):
        raise IntegrityError("some other constraint")

    monkeypatch.setattr(ChangeSet.objects, "create", failing_create)

    with pytest.raises(IntegrityError):
        live._append(user, Issue, issue.pk, timezone.now(), [["comicsdb.historicalissue", 1]])


def test_refs_go_to_a_new_changeset_if_the_one_opened_meanwhile_is_decided(
    issue, user_at, monkeypatch
):
    """Another request opens the changeset, then a review decides it, both between this
    one finding none and appending to it: a new changeset is opened for the refs.
    """
    user = user_at(Tier.T1)
    live._append(user, Issue, issue.pk, timezone.now(), [["comicsdb.historicalissue", 1]])
    opened = _issue_changesets(issue).get()
    update = QuerySet.update
    calls = []

    def racing(queryset, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return 0  # Finds none, so opening one fails on the constraint.
        if len(calls) == 2:
            update(ChangeSet.objects.filter(pk=opened.pk), status=ChangeSet.Status.APPROVED)
        return update(queryset, **kwargs)

    monkeypatch.setattr(QuerySet, "update", racing)
    live._append(user, Issue, issue.pk, timezone.now(), [["comicsdb.historicalissue", 2]])

    opened.refresh_from_db()
    assert opened.history_refs == [["comicsdb.historicalissue", 1]]
    new = _issue_changesets(issue).get(status=ChangeSet.Status.PENDING)
    assert new.history_refs == [["comicsdb.historicalissue", 2]]


def test_jsonb_concat_is_parenthesized(db):
    """So it keeps its meaning inside another expression's SQL: ``||`` has the same
    precedence as ``@>``, ``->`` and the other jsonb operators.
    """
    concat = live._JSONBConcat(F("history_refs"), Value([], output_field=JSONField()))

    sql = str(ChangeSet.objects.annotate(refs=concat).values("refs").query)

    assert '("moderation_changeset"."history_refs" || ' in sql


def test_queueing_an_edit_reads_the_editors_tier_afresh(issue, website_request):
    """Whether an edit is reviewed is decided with the tier its editor has when it is
    saved, not one the request read earlier (e.g. before a flag demoted them).
    """
    permissions.for_request(website_request).set_tier(Tier.T2)  # Earlier, trusted.

    issue.desc = "Changed"
    issue.save()

    assert _issue_changesets(issue).exists()

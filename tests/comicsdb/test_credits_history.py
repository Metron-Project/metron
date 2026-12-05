"""Tests for Credits history tracking."""

import pytest
from django.urls import reverse
from rest_framework import status

from comicsdb.models.credits import Credits, Role
from comicsdb.services import CHANGE_REASON_MAX_LENGTH, copy_credits

HTML_REDIRECT_CODE = 302


@pytest.fixture
def artist(db):
    return Role.objects.create(name="Artist", order=30)


def _role_ids(record):
    return {row.role_id for row in record.role.all()}


def _issue_form_data(issue, **credit_fields):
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
        **credit_fields,
    }


def test_credit_history_records_roles(basic_issue, john_byrne, writer, artist):
    credit = Credits.objects.create(issue=basic_issue, creator=john_byrne)
    credit.role.add(writer)
    credit.role.add(artist)
    credit.role.remove(writer)

    records = list(credit.history.all())
    assert [r.history_type for r in records] == ["~", "~", "~", "+"]
    assert _role_ids(records[0]) == {artist.pk}
    assert _role_ids(records[1]) == {writer.pk, artist.pk}
    assert _role_ids(records[-1]) == set()


def test_credit_history_excludes_modified(basic_issue, john_byrne):
    credit = Credits.objects.create(issue=basic_issue, creator=john_byrne)
    credit.save()

    latest, previous = credit.history.all()[:2]
    assert not hasattr(latest, "modified")
    assert latest.diff_against(previous).changes == []


def test_credit_deletion_tracked(basic_issue, john_byrne):
    credit = Credits.objects.create(issue=basic_issue, creator=john_byrne)
    credit_id = credit.pk
    credit.delete()

    assert Credits.history.filter(id=credit_id).first().history_type == "-"
    assert Credits.history.filter(issue_id=basic_issue.pk).count() == 2


def test_issue_form_credit_history_user(
    auto_login_user, basic_issue, john_byrne, walter_simonson, writer, artist
):
    """Credits added, changed and deleted via the issue form record the editor and roles."""
    changed = Credits.objects.create(issue=basic_issue, creator=john_byrne)
    changed.role.add(writer)
    deleted = Credits.objects.create(issue=basic_issue, creator=walter_simonson)
    client, user = auto_login_user()
    new_creator = type(john_byrne).objects.create(
        name="New Creator", slug="new-creator", created_by=user, edited_by=user
    )

    data = _issue_form_data(
        basic_issue,
        **{
            "credits-TOTAL_FORMS": "3",
            "credits-INITIAL_FORMS": "2",
            "credits-0-id": changed.pk,
            "credits-0-issue": basic_issue.pk,
            "credits-0-creator": john_byrne.pk,
            "credits-0-role": [artist.pk],
            "credits-1-id": deleted.pk,
            "credits-1-issue": basic_issue.pk,
            "credits-1-creator": walter_simonson.pk,
            "credits-1-role": [writer.pk],
            "credits-1-DELETE": "on",
            "credits-2-creator": new_creator.pk,
            "credits-2-role": [writer.pk],
        },
    )
    resp = client.post(reverse("issue:update", kwargs={"slug": basic_issue.slug}), data=data)
    assert resp.status_code == HTML_REDIRECT_CODE

    added = Credits.objects.get(issue=basic_issue, creator=new_creator)
    added_latest = added.history.first()
    assert {r.history_user for r in added.history.all()} == {user}
    assert _role_ids(added_latest) == {writer.pk}

    changed_latest = changed.history.first()
    assert changed_latest.history_user == user
    assert _role_ids(changed_latest) == {artist.pk}

    deleted_latest = Credits.history.filter(id=deleted.pk).first()
    assert deleted_latest.history_type == "-"
    assert deleted_latest.history_user == user


def test_api_credit_history_user(
    api_client_with_staff_credentials, basic_issue, john_byrne, writer
):
    client = api_client_with_staff_credentials

    resp = client.post(
        reverse("api:credits-list"),
        data=[{"issue": basic_issue.pk, "creator": john_byrne.pk, "role": [writer.pk]}],
        format="json",
    )
    assert resp.status_code == status.HTTP_201_CREATED
    credit = Credits.objects.get(issue=basic_issue, creator=john_byrne)
    # The create ("+") and the role add ("~") both record the API user.
    users = {r.history_user for r in credit.history.all()}
    assert len(users) == 1
    user = users.pop()
    assert user is not None
    assert user.is_staff
    assert _role_ids(credit.history.first()) == {writer.pk}


def test_copy_credits_truncates_long_change_reason(basic_issue, john_byrne, writer, create_user):
    """A long series name can't push the change reason past the column's 100 characters."""
    user = create_user()
    source = Credits.objects.create(issue=basic_issue, creator=john_byrne)
    source.role.add(writer)
    target = type(basic_issue).objects.create(
        series=basic_issue.series,
        number="2",
        slug="final-crisis-2",
        cover_date=basic_issue.cover_date,
        created_by=user,
        edited_by=user,
    )

    copy_credits(target, [source], user, change_reason="Copied from " + "X" * 200)

    record = Credits.objects.get(issue=target).history.get()
    assert len(record.history_change_reason) == CHANGE_REASON_MAX_LENGTH
    assert record.history_change_reason.startswith("Copied from XXX")
    assert _role_ids(record) == {writer.pk}


def test_copy_credits_without_history(settings, basic_issue, john_byrne, writer, create_user):
    settings.SIMPLE_HISTORY_ENABLED = False
    user = create_user()
    source = Credits.objects.create(issue=basic_issue, creator=john_byrne)
    source.role.add(writer)
    target = type(basic_issue).objects.create(
        series=basic_issue.series,
        number="2",
        slug="final-crisis-2",
        cover_date=basic_issue.cover_date,
        created_by=user,
        edited_by=user,
    )

    copy_credits(target, [source], user)

    copied = Credits.objects.get(issue=target)
    assert list(copied.role.all()) == [writer]
    assert not copied.history.exists()

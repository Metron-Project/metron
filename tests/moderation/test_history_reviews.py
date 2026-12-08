"""Review status and notes on an object's history page (#713)."""

from http import HTTPStatus

import pytest
from django.urls import reverse

from comicsdb.models import Credits
from moderation.models import ChangeSet, Tier
from moderation.review import add_comment, approve, reject
from tests.moderation.helpers import changeset_for, client_for, held_changeset


def history(client, issue):
    response = client.get(reverse("issue:history", kwargs={"slug": issue.slug}))
    assert response.status_code == HTTPStatus.OK
    return response


@pytest.fixture
def reviewed_edit(issue, reviewer, website_request):
    """A T1 contributor's live edit of ``issue``, approved with a comment."""
    issue.desc = "New description"
    issue.save()
    changeset = changeset_for(issue)
    add_comment(changeset, reviewer, "Matches the solicitation.")
    approve(changeset, reviewer)
    changeset.refresh_from_db()
    return changeset


def test_an_edit_shows_its_review_and_notes(reviewed_edit, issue, user_at):
    response = history(client_for(user_at(Tier.T1)), issue)

    [edit] = [record for record in response.context["history_list"] if record.review]
    assert edit.review == reviewed_edit
    assert edit.show_review_comments
    content = response.content.decode()
    assert "Matches the solicitation." in content
    assert reverse("moderation:detail", args=[reviewed_edit.pk]) in content


def test_the_review_links_only_for_those_who_may_open_it(reviewed_edit, issue, user_at):
    response = history(client_for(user_at(Tier.T0)), issue)

    content = response.content.decode()
    # The status and notes are public; the changeset page isn't, to a T0.
    assert "Matches the solicitation." in content
    assert reverse("moderation:detail", args=[reviewed_edit.pk]) not in content


def test_a_changesets_notes_are_shown_once(issue, reviewer, website_request, user_at):
    issue.desc = "First"
    issue.save()
    issue.title = ""
    issue.cover_date = issue.cover_date.replace(day=2)
    issue.save()
    changeset = changeset_for(issue)
    add_comment(changeset, reviewer, "One note.")

    response = history(client_for(user_at(Tier.T1)), issue)

    reviewed = [record for record in response.context["history_list"] if record.review]
    assert reviewed
    assert sum(record.show_review_comments for record in reviewed) == 1
    assert response.content.decode().count("One note.") == 1


def test_a_childs_edit_shows_the_review_of_its_object(
    credited_issue, creator, artist, reviewer, website_request, user_at
):
    credit = Credits.objects.get(issue=credited_issue, creator=creator)
    credit.role.add(artist)
    changeset = changeset_for(credited_issue)
    approve(changeset, reviewer)

    response = history(client_for(user_at(Tier.T1)), credited_issue)

    credit_records = [
        record
        for record in response.context["history_list"]
        if record.instance_type is Credits and record.review
    ]
    assert credit_records
    assert credit_records[0].review == changeset


def test_held_changes_not_applied_are_listed(submit_issue_edit, issue, reviewer, user_at):
    submit_issue_edit(issue, desc="Proposed description")
    reject(held_changeset(), reviewer, "Not the solicitation text.")
    submit_issue_edit(issue, desc="Second try")
    waiting = held_changeset_waiting()

    response = history(client_for(user_at(Tier.T1)), issue)

    unapplied = response.context["unapplied_changes"]
    assert [changeset.status for changeset in unapplied] == ["pending", "rejected"]
    assert unapplied[0] == waiting
    assert "Not the solicitation text." in response.content.decode()


def held_changeset_waiting():
    return ChangeSet.objects.get(mode=ChangeSet.Mode.HELD, status=ChangeSet.Status.PENDING)


def test_no_review_column_while_moderation_is_off(settings, issue, create_user):
    settings.MODERATION_ENABLED = False

    response = history(client_for(create_user()), issue)

    assert "review_enabled" not in response.context
    assert "Changes not applied" not in response.content.decode()

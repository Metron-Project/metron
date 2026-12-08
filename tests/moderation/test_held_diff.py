"""Held changes (#711): what the reviewer and the contributor are shown."""

from django import forms
from django.contrib.postgres.forms import SimpleArrayField
from django.urls import reverse

from comicsdb.models import Issue
from moderation import held
from moderation.models import Tier
from moderation.review import reject
from tests.moderation.conftest import issue_form_data
from tests.moderation.helpers import client_for, credit_fields, held_changeset


def test_the_diff_shows_changed_fields_and_new_rows(submit_issue_edit, issue, creator, writer):
    submit_issue_edit(issue, desc="A new description", **credit_fields(creator, writer))

    result = held.describe(held_changeset())

    assert result.problems == []
    assert [(c.label, c.new) for c in result.fields] == [("Description", "A new description")]
    credit_rows = next(f for f in result.formsets if f.rows)
    [row] = credit_rows.rows
    assert (row.kind, row.label) == ("+", str(creator))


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


def test_a_row_added_then_removed_isnt_shown(submit_issue_edit, issue, creator, writer):
    removed = {**credit_fields(creator, writer), "credits-0-DELETE": "on"}
    submit_issue_edit(issue, desc="A new description", **removed)

    diff = held.describe(held_changeset())

    assert not any(formset.rows for formset in diff.formsets)
    assert [change.label for change in diff.fields] == ["Description"]


def test_a_create_doesnt_show_unchecked_boxes(moderation_on, t0_client, issue):
    t0_client.post(reverse("issue:create"), data=issue_form_data(issue, number="2"))

    diff = held.describe(held_changeset())

    assert diff.fields
    assert "False" not in [change.new for change in diff.fields]


def test_problems_are_worded_for_who_reads_them(submit_issue_edit, t0_client, issue, user_at):
    submit_issue_edit(issue, desc="A new description")
    changeset = held_changeset()
    edited = Issue.objects.get(pk=issue.pk)
    edited.desc = "Edited meanwhile"
    edited.save()
    url = reverse("moderation:detail", args=[changeset.pk])

    contributor_page = t0_client.get(url).content.decode()
    reviewer_page = client_for(user_at(Tier.T2)).get(url).content.decode()

    assert str(held.STALE_MESSAGE).replace("'", "&#x27;") in contributor_page
    assert "You can withdraw it" in contributor_page
    assert "accuracy" not in contributor_page
    assert "won't cost them accuracy" in reviewer_page


def test_form_only_flags_arent_shown(submit_issue_edit, issue):
    submit_issue_edit(issue, desc="A new description", desc_solicitation_kept="on")

    diff = held.describe(held_changeset())

    assert [change.label for change in diff.fields] == ["Description"]


def test_a_value_the_form_changes_in_clean_is_shown(submit_issue_edit, issue):
    """The issue form unsets desc_is_solicitation when the description changes."""
    Issue.objects.filter(pk=issue.pk).update(desc="Solicited text", desc_is_solicitation=True)
    issue.refresh_from_db()

    submit_issue_edit(issue, desc="A new description", desc_is_solicitation="on")
    diff = held.describe(held_changeset())

    assert sorted(change.label for change in diff.fields) == sorted(
        ["Description", str(Issue._meta.get_field("desc_is_solicitation").verbose_name)]
    )


def test_a_rejected_change_still_shows_what_it_proposed(
    submit_issue_edit, t0_client, issue, user_at
):
    submit_issue_edit(issue, desc="A new description")
    changeset = held_changeset()
    reject(changeset, user_at(Tier.T2), "Wrong cover date.")

    page = t0_client.get(reverse("moderation:detail", args=[changeset.pk]))

    assert page.context["held_diff"].fields
    assert "A new description" in page.content.decode()
    assert not page.context["held_diff"].problems

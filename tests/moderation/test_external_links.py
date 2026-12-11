"""External ids on a changeset's page: links to the Comic Vine and GCD pages they name."""

from django.urls import reverse

from moderation import diff, held
from moderation.models import Tier
from tests.moderation.helpers import changeset_for, client_for, held_changeset


def test_a_live_change_links_its_external_ids(issue, website_request):
    issue.cv_id = 123
    issue.gcd_id = 456
    issue.save()

    records, _hidden = diff.describe(changeset_for(issue))

    changes = {change.field: change for change in records[0].delta.changes}
    assert changes["cv_id"].old_link == ""
    assert changes["cv_id"].new_link == "https://comicvine.gamespot.com/issue/4000-123/"
    assert changes["gcd_id"].new_link == "https://www.comics.org/issue/456/"


def test_a_held_change_links_its_external_ids(submit_issue_edit, issue):
    issue.cv_id = 100
    issue.save()
    submit_issue_edit(issue, cv_id="123", gcd_id="456")

    result = held.describe(held_changeset())

    changes = {change.label: change for change in result.fields}
    assert changes["Comic Vine ID"].old_link == "https://comicvine.gamespot.com/issue/4000-100/"
    assert changes["Comic Vine ID"].new_link == "https://comicvine.gamespot.com/issue/4000-123/"
    assert changes["GCD ID"].old_link == ""
    assert changes["GCD ID"].new_link == "https://www.comics.org/issue/456/"


def test_the_review_page_shows_the_links(submit_issue_edit, issue, user_at):
    submit_issue_edit(issue, cv_id="123")
    changeset = held_changeset()

    response = client_for(user_at(Tier.T2)).get(reverse("moderation:detail", args=[changeset.pk]))

    assert 'href="https://comicvine.gamespot.com/issue/4000-123/"' in response.content.decode()

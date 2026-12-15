"""Links to the Comic Vine and GCD pages an object's external ids name."""

import pytest
from django.urls import reverse

from comicsdb.external_links import external_url
from comicsdb.models import Issue, Universe


@pytest.mark.parametrize(
    ("model", "field_name", "value", "expected"),
    [
        (Issue, "cv_id", 123, "https://comicvine.gamespot.com/issue/4000-123/"),
        (Issue, "gcd_id", "456", "https://www.comics.org/issue/456/"),
        (Universe, "gcd_id", 7, "https://www.comics.org/universe/7/"),
        (Universe, "cv_id", 7, ""),
        (Issue, "number", 1, ""),
        (Issue, "cv_id", None, ""),
        (Issue, "cv_id", "", ""),
        (Issue, "cv_id", "abc", ""),
        (Issue, "cv_id", 0, ""),
    ],
)
def test_external_url(model, field_name, value, expected):
    assert external_url(model, field_name, value) == expected


def test_a_model_gives_its_external_urls(wwh_arc):
    wwh_arc.cv_id = 123
    wwh_arc.gcd_id = 456

    assert wwh_arc.cv_url == "https://comicvine.gamespot.com/story-arc/4045-123/"
    assert wwh_arc.gcd_url == "https://www.comics.org/story_arc/456/"


def test_a_model_without_external_ids_has_no_urls(wwh_arc):
    assert wwh_arc.cv_url == ""
    assert wwh_arc.gcd_url == ""


def test_the_detail_page_links_the_external_ids(auto_login_user, wwh_arc):
    client, _user = auto_login_user()
    wwh_arc.cv_id = 123
    wwh_arc.gcd_id = 456
    wwh_arc.save()

    content = client.get(reverse("arc:detail", kwargs={"slug": wwh_arc.slug})).content.decode()

    assert 'href="https://comicvine.gamespot.com/story-arc/4045-123/"' in content
    assert 'href="https://www.comics.org/story_arc/456/"' in content

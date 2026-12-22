"""Looking urlpaths up, their managers, what happens to the children of a deleted article,
and where a reader who must log in is sent."""

import pytest
from django.contrib.auth.models import AnonymousUser
from django.template import Context, Template
from django.test import RequestFactory
from django.urls import reverse

from wiki.conf import settings as wiki_settings
from wiki.models import Article, URLPath

pytestmark = pytest.mark.django_db


@pytest.fixture
def heroes(wiki_root):
    heroes = URLPath.create_urlpath(wiki_root, "heroes", title="Heroes")
    URLPath.create_urlpath(heroes, "zatanna", title="Zatanna")
    URLPath.create_urlpath(heroes, "batman", title="Batman")
    return heroes


# get_by_path


def test_get_by_path_ignores_case_and_slashes(heroes):
    found = URLPath.get_by_path("/Heroes/BATMAN/")

    assert found.slug == "batman"
    assert [ancestor.slug for ancestor in found.cached_ancestors] == [None, "heroes"]


def test_get_by_path_can_be_case_sensitive(heroes, monkeypatch):
    monkeypatch.setattr(wiki_settings, "URL_CASE_SENSITIVE", True)

    assert URLPath.get_by_path("heroes/batman/").slug == "batman"
    with pytest.raises(URLPath.DoesNotExist):
        URLPath.get_by_path("heroes/Batman/")


def test_get_by_path_of_nothing_is_the_root(wiki_root):
    assert URLPath.get_by_path("/") == wiki_root


# Managers


def test_urlpaths_come_in_tree_order_with_the_article_filters(heroes, wiki_user):
    slugs = [urlpath.slug for urlpath in URLPath.objects.all()]
    assert slugs == [None, "heroes", "zatanna", "batman"]

    readable = URLPath.objects.can_read(wiki_user).active().select_related_common()
    assert readable.count() == 4


def test_children_come_by_title(heroes):
    # As the macros plugin's article list asks for them.
    children = heroes.children.active().default_order()

    assert [child.slug for child in children] == ["batman", "zatanna"]


def test_articles_have_the_article_filters(heroes):
    assert Article.objects.can_read(AnonymousUser()).active().count() == 4
    assert Article.objects.can_write(AnonymousUser()).count() == 4


# Deleting an article with children


def test_deleting_articles_with_children_makes_one_lost_and_found(wiki_root, heroes):
    # (The children themselves don't end up there: they're collected for deletion, by
    # cascade, before the handler moves them.)
    villains = URLPath.create_urlpath(wiki_root, "villains", title="Villains")
    URLPath.create_urlpath(villains, "joker", title="Joker")

    heroes.article.delete()
    villains.article.delete()

    lost = URLPath.objects.get(slug=wiki_settings.LOST_AND_FOUND_SLUG)
    assert lost.parent == wiki_root
    assert not lost.article.other_read


# Logging in to read


@pytest.fixture
def private(wiki_root):
    return URLPath.create_urlpath(
        wiki_root,
        "private",
        title="Private",
        article_kwargs={"other_read": False, "group_read": False},
    )


def test_an_anonymous_reader_is_sent_to_log_in_and_back(client, private):
    url = reverse("wiki:get", kwargs={"path": private.path})

    response = client.get(url + "?a=1")

    assert response.status_code == 302
    assert response.url == f"{wiki_settings.LOGIN_URL}?next={url}%3Fa%3D1"


def test_the_login_url_tag_comes_back_to_the_page():
    request = RequestFactory().get("/wiki/somewhere/?a=1")

    rendered = Template("{% load wiki_tags %}{% login_url %}").render(Context({"request": request}))

    assert rendered == f"{wiki_settings.LOGIN_URL}?next=/wiki/somewhere/%3Fa%3D1"

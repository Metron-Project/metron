"""An article page's queries don't grow with its children (the sub-articles dropdown), and a
urlpath's ancestors are read from the database at most once."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from wiki.conf import settings as wiki_settings
from wiki.models import ArticleRevision, URLPath

TABS = ["wiki:get", "wiki:edit", "wiki:history", "wiki:source", "wiki:dir"]


@pytest.fixture
def parent(wiki_root):
    """``/a/b/``: an article two levels down, so its ancestors aren't only the root."""
    a = URLPath.create_urlpath(wiki_root, "a", title="A", content="a")
    return URLPath.create_urlpath(a, "b", title="B", content="b")


def add_children(parent, count, start=0):
    for i in range(start, start + count):
        URLPath.create_urlpath(parent, f"c{i}", title=f"Child {i}", content="c")


def count_queries(client, url):
    with CaptureQueriesContext(connection) as ctx:
        response = client.get(url)
    assert response.status_code == 200
    return len(ctx.captured_queries)


@pytest.mark.parametrize("tab", TABS)
def test_tab_queries_do_not_grow_with_children(logged_in_client, parent, tab, settings):
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.dummy.DummyCache"}}
    url = reverse(tab, kwargs={"path": parent.path})
    add_children(parent, 2)
    logged_in_client.get(url)  # Warm per-process caches (content types, sites, sessions).
    few = count_queries(logged_in_client, url)
    add_children(parent, 8, start=2)
    many = count_queries(logged_in_client, url)
    assert many == few


def test_dropdown_lists_readable_live_children_by_title(logged_in_client, parent):
    URLPath.create_urlpath(parent, "zeta", title="Zeta", content="z")
    URLPath.create_urlpath(parent, "alpha", title="Alpha", content="a")
    gone = URLPath.create_urlpath(parent, "gone", title="Gone", content="g")
    revision = ArticleRevision()
    revision.inherit_predecessor(gone.article)
    revision.deleted = True
    gone.article.add_revision(revision)
    URLPath.create_urlpath(
        parent,
        "secret",
        title="Secret",
        content="s",
        article_kwargs={"other_read": False, "group_read": False},
    )

    response = logged_in_client.get(reverse("wiki:get", kwargs={"path": parent.path}))

    children = response.context["children_slice"]
    assert [child.article.current_revision.title for child in children] == ["Alpha", "Zeta"]
    assert [child.path for child in children] == ["a/b/alpha/", "a/b/zeta/"]
    assert not response.context["children_slice_more"]


def test_dropdown_stops_at_the_limit(logged_in_client, parent, monkeypatch):
    monkeypatch.setattr(wiki_settings, "SHOW_MAX_CHILDREN", 3)
    add_children(parent, 5)
    response = logged_in_client.get(reverse("wiki:get", kwargs={"path": parent.path}))

    assert len(response.context["children_slice"]) == 3
    assert response.context["children_slice_more"]


def test_ancestors_are_read_once(parent, django_assert_num_queries):
    child = URLPath.objects.select_related("parent").get(pk=parent.pk)
    with django_assert_num_queries(1):
        assert child.path == "a/b/"
    with django_assert_num_queries(0):
        assert child.path == "a/b/"
        assert [a.slug for a in child.cached_ancestors] == [None, "a"]


def test_root_ancestors_cost_no_query(wiki_root, django_assert_num_queries):
    root = URLPath.objects.get(pk=wiki_root.pk)
    with django_assert_num_queries(0):
        assert root.cached_ancestors == []
        assert root.path == ""


def test_ancestors_found_by_path_cost_no_query(parent, django_assert_num_queries):
    found = URLPath.get_by_path("a/b/")
    with django_assert_num_queries(0):
        assert found.path == "a/b/"
        assert [ancestor.path for ancestor in found.cached_ancestors] == ["", "a/"]

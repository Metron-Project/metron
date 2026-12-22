"""An article page's queries don't grow with its children (the sub-articles dropdown), nor a
list's with its articles (search, deleted articles); a urlpath's ancestors are read from the
database at most once; a form page builds its form once."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse, reverse_lazy

from wiki import forms as wiki_forms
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


# Lists of articles: search results and deleted articles


def add_searchable(parent, count, start=0):
    for i in range(start, start + count):
        URLPath.create_urlpath(parent, f"s{i}", title=f"Searchable {i}", content="needle")


def add_deleted(parent, count, start=0):
    for i in range(start, start + count):
        urlpath = URLPath.create_urlpath(parent, f"d{i}", title=f"Gone {i}", content="d")
        revision = ArticleRevision()
        revision.inherit_predecessor(urlpath.article)
        revision.deleted = True
        urlpath.article.add_revision(revision)


@pytest.mark.parametrize(
    "url", [reverse_lazy("wiki:search"), reverse_lazy("wiki:search", kwargs={"path": "a/"})]
)
def test_search_queries_do_not_grow_with_results(logged_in_client, parent, url):
    url = f"{url}?q=needle"
    add_searchable(parent, 2)
    logged_in_client.get(url)
    few = count_queries(logged_in_client, url)
    add_searchable(parent, 8, start=2)
    many = count_queries(logged_in_client, url)
    assert many == few


def test_search_results_link_to_their_paths(logged_in_client, parent):
    add_searchable(parent, 2)

    content = logged_in_client.get(reverse("wiki:search") + "?q=needle").content.decode()

    assert 'href="/wiki/a/b/s0/"' in content
    assert "<strong>needle</strong>" in content
    assert "returned <strong>2</strong> results" in content


def test_the_deleted_list_queries_do_not_grow_with_articles(admin_client, parent):
    url = reverse("wiki:deleted_list")
    add_deleted(parent, 2)
    admin_client.get(url)
    few = count_queries(admin_client, url)
    add_deleted(parent, 8, start=2)
    many = count_queries(admin_client, url)
    assert many == few


def test_the_deleted_list_shows_only_deleted_articles_at_their_paths(admin_client, parent):
    add_deleted(parent, 2)
    add_searchable(parent, 1)

    response = admin_client.get(reverse("wiki:deleted_list"))

    articles = response.context["deleted_articles"]
    assert [article.get_absolute_url() for article in articles] == [
        "/wiki/a/b/d0/",
        "/wiki/a/b/d1/",
    ]


# Forms


@pytest.mark.parametrize(
    ("form_name", "page", "method", "data"),
    [
        ("EditForm", "wiki:edit", "get", None),
        ("EditForm", "wiki:edit", "post", {"save": "1", "title": ""}),
        ("CreateForm", "wiki:create", "get", None),
        ("CreateForm", "wiki:create", "post", {"title": "", "slug": ""}),
        ("DeleteForm", "wiki:delete", "get", None),
        ("MoveForm", "wiki:move", "get", None),
    ],
)
def test_a_form_page_builds_its_form_once(
    logged_in_client, parent, monkeypatch, form_name, page, method, data
):
    form_class = getattr(wiki_forms, form_name)
    built = []
    original = form_class.__init__

    def counting_init(self, *args, **kwargs):
        built.append(self)
        original(self, *args, **kwargs)

    monkeypatch.setattr(form_class, "__init__", counting_init)
    url = reverse(page, kwargs={"path": parent.path})

    response = getattr(logged_in_client, method)(url, data)

    assert response.status_code == 200
    assert len(built) == 1

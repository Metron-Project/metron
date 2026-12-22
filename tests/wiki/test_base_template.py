"""The wiki's pages use the site's base template."""

import re

import pytest
from django.conf import settings
from django.urls import reverse

from wiki.models import URLPath

pytestmark = pytest.mark.django_db


@pytest.fixture
def root(db):
    return URLPath.create_root(title="Root", content="Welcome to the wiki.")


@pytest.fixture
def logged_in(client, create_user):
    client.force_login(create_user())
    return client


def page(client, name, **kwargs):
    response = client.get(reverse(name, kwargs=kwargs or {"path": ""}))
    return response.content.decode()


def test_an_article_page_has_the_sites_base(root, logged_in):
    content = page(logged_in, "wiki:get")

    # HTMX, with the CSRF header on the body, as on the rest of the site.
    assert "htmx" in content
    assert 'hx-headers=\'{"x-csrftoken":' in content
    assert '<html lang="en">' in content
    assert 'href="/static/wiki/css/wiki.css"' in content
    assert 'id="main-content"' in content
    title = re.search(r"<title>(.*?)</title>", content, re.S).group(1)
    assert " ".join(title.split()) == "Root - Metron Wiki"


def test_the_page_language_and_title_follow_the_users_language(root, logged_in):
    logged_in.cookies["django_language"] = "it"

    content = page(logged_in, "wiki:get")

    assert '<html lang="it">' in content
    assert "Wiki di Metron" in re.search(r"<title>(.*?)</title>", content, re.S).group(1)


def test_messages_are_shown_once_with_the_sites_partial(root, logged_in):
    logged_in.post(
        reverse("wiki:plugin", kwargs={"slug": "watch", "article_id": root.article.pk}),
        {"action": "unwatch"},
    )

    content = page(logged_in, "wiki:get")

    assert content.count("You are no longer watching Root.") == 1
    assert "data-auto-dismiss" in content


def test_plugins_still_add_their_scripts_after_the_wikis(root, logged_in):
    content = page(logged_in, "wiki:edit")

    core = content.index("wiki/js/core.js")
    editor = content.index("wiki/js/editor.js")
    # jQuery and core.js come first: the scripts plugins add rely on them.
    assert content.index("wiki/js/jquery-3.6.0.min.js") < core < editor


def test_the_navbar_burger_is_toggled_once(root, logged_in):
    content = page(logged_in, "wiki:get")

    # The navbar toggles its own burger; core.js no longer does it a second time.
    assert "navbar-burger" in content
    script = (settings.BASE_DIR / "wiki/static/wiki/js/core.js").read_text()
    assert "navbar-burger" not in script


def test_a_preview_is_a_bare_page(root, logged_in):
    response = logged_in.post(
        reverse("wiki:preview", kwargs={"path": ""}),
        {
            "title": "Preview title",
            "content": "Some *previewed* text.",
            "current_revision": root.article.current_revision.pk,
        },
    )

    content = response.content.decode()
    assert "Preview title" in content
    assert "<em>previewed</em>" in content
    # No navbar or footer in the frame.
    assert "navbar-burger" not in content
    assert 'id="main-content"' not in content


def test_a_paginated_wiki_page_has_no_empty_pagination_section(root, logged_in):
    for n in range(31):  # The listing shows 30 a page.
        URLPath.create_urlpath(root, f"page-{n}", title=f"Page {n}")

    response = logged_in.get(reverse("wiki:dir", kwargs={"path": ""}))

    assert response.context["is_paginated"]
    # The site's pagination section, which wiki pages don't fill, is left out.
    assert '<section class="section">' not in response.content.decode()

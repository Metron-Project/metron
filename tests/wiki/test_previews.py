"""Article previews: loaded into a modal with HTMX, or a page of their own without it."""

from http import HTTPStatus

import pytest
from django.urls import reverse

from wiki.core.plugins import registry as plugin_registry
from wiki.models import ArticleRevision, URLPath

pytestmark = pytest.mark.django_db

HTMX = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture
def article(db):
    return URLPath.create_root(title="Root", content="The first version.").article


@pytest.fixture
def client(client, create_user):
    client.force_login(create_user())
    return client


@pytest.fixture
def older(article):
    """The article's first revision, after which there is a second."""
    first = article.current_revision
    revision = ArticleRevision()
    revision.inherit_predecessor(article)
    revision.content = "The second version."
    article.add_revision(revision)
    return first


def preview_data(article):
    return {
        "title": "Preview title",
        "content": "Some *previewed* text.",
        "current_revision": article.current_revision.pk,
    }


def test_an_htmx_preview_is_the_content_alone(client, article):
    response = client.post(
        reverse("wiki:preview", kwargs={"path": ""}), preview_data(article), **HTMX
    )

    content = response.content.decode()
    assert "<em>previewed</em>" in content
    assert "Preview title" in content
    assert "<html" not in content


def test_without_htmx_a_preview_is_a_page_of_its_own(client, article):
    response = client.post(reverse("wiki:preview", kwargs={"path": ""}), preview_data(article))

    content = response.content.decode()
    assert "<html" in content
    assert "<em>previewed</em>" in content
    # Nothing frames it any more, so the site's default refusal applies again.
    assert response["X-Frame-Options"] == "DENY"


def test_a_revision_preview(client, article, older):
    response = client.get(
        reverse("wiki:preview_revision", kwargs={"article_id": article.pk}),
        {"r": older.pk},
        **HTMX,
    )

    content = response.content.decode()
    assert "The first version." in content
    assert "<html" not in content


def test_a_merge_preview(client, article, older):
    response = client.get(
        reverse(
            "wiki:merge_revision_preview",
            kwargs={"article_id": article.pk, "revision_id": older.pk},
        ),
        **HTMX,
    )

    assert response.status_code == HTTPStatus.OK
    content = response.content.decode()
    assert "Previewing merge between" in content
    assert "<html" not in content


def test_the_edit_page_previews_with_htmx(client, article):
    content = client.get(reverse("wiki:edit", kwargs={"path": ""})).content.decode()

    assert f'hx-post="{reverse("wiki:preview", kwargs={"path": ""})}"' in content
    assert 'hx-target="#previewContent"' in content
    assert "<iframe" not in content


def test_the_history_page_previews_with_htmx(client, article, older):
    content = client.get(reverse("wiki:history", kwargs={"path": ""})).content.decode()

    assert "hx-get=" in content
    assert 'id="previewContent"' in content
    assert 'id="mergeContent"' in content
    assert "<iframe" not in content
    assert "resizeBulmaModalIframe" not in content


def test_previews_vary_on_htmx(client, article, older):
    preview = client.post(reverse("wiki:preview", kwargs={"path": ""}), preview_data(article))
    merge = client.get(
        reverse(
            "wiki:merge_revision_preview",
            kwargs={"article_id": article.pk, "revision_id": older.pk},
        )
    )

    assert "HX-Request" in preview["Vary"]
    assert "HX-Request" in merge["Vary"]


class MediaPlugin:
    """A plugin whose rendered articles need CSS and JavaScript of their own."""

    slug = "media-test"

    class RenderMedia:
        js = ["wiki/test/render.js"]
        css = {"screen": "wiki/test/render.css"}


@pytest.mark.parametrize("page", ["wiki:edit", "wiki:history"])
def test_pages_with_previews_load_what_rendering_an_article_needs(
    client, article, page, monkeypatch
):
    # A preview loaded into the modal can't add its plugins' CSS and JavaScript itself.
    # The URL is reversed first: the URLconf, if not loaded yet, would ask the fake plugin
    # for URLs it hasn't got.
    url = reverse(page, kwargs={"path": ""})
    monkeypatch.setitem(plugin_registry._cache, MediaPlugin, MediaPlugin())

    content = client.get(url).content.decode()

    assert "wiki/test/render.js" in content
    assert "wiki/test/render.css" in content


def test_the_history_modals_wait_for_their_preview_before_linking_it(client, article, older):
    # Each modal starts loading afresh, sets its link once its preview has loaded, and
    # says so if it failed (HTMX doesn't swap in an error response): it can't show one
    # revision with a link to another.
    content = client.get(reverse("wiki:history", kwargs={"path": ""})).content.decode()

    assert 'hx-on::after-request="wikiHistory.previewLoaded(event, this)"' in content
    assert '<template id="wikiHistoryLoading">' in content
    assert '<template id="wikiHistoryFailed">' in content
    assert "There was some sort of error accessing this page. Sorry!" in content

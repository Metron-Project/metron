"""The attachments search as you type, and the Watch button swapping itself, with HTMX."""

from http import HTTPStatus

import pytest
from django.contrib.messages import get_messages
from django.test import Client
from django.urls import reverse

from wiki.models import URLPath
from wiki.plugins.attachments.models import Attachment, AttachmentRevision
from wiki.plugins.watch import services

pytestmark = pytest.mark.django_db

HTMX = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture
def root(db):
    return URLPath.create_root(title="Root", content="x")


@pytest.fixture
def user(create_user):
    return create_user()


@pytest.fixture
def client(client, user):
    client.force_login(user)
    return client


@pytest.fixture
def notes(root):
    """A file attached to another article, to be found and added to the root."""
    other = URLPath.create_urlpath(root, "other", title="Other", content="x").article
    attachment = Attachment(article=other, original_filename="Meeting-Notes.txt")
    attachment.save()
    attachment.articles.add(other)
    revision = AttachmentRevision(attachment=attachment, file="wiki/Meeting-Notes.txt")
    revision.save()
    attachment.current_revision = revision
    attachment.save()
    return attachment


def search_url():
    return reverse("wiki:attachments_search", kwargs={"path": ""})


# The attachments search.


def test_the_search_field_searches_as_you_type(client, root):
    content = client.get(search_url()).content.decode()

    assert f'hx-get="{search_url()}"' in content
    assert 'hx-trigger="input changed delay:300ms, search"' in content
    assert 'hx-target="#attachment_results"' in content
    assert 'id="attachment_results"' in content


def test_an_htmx_search_returns_only_the_results(client, notes):
    response = client.get(search_url(), {"query": "notes"}, **HTMX)

    content = response.content.decode()
    # Found in any case ("notes" in "Meeting-Notes.txt").
    assert "Meeting-Notes.txt" in content
    assert "<html" not in content
    assert "attachment_results" not in content  # The partial alone, not its container.


def test_without_htmx_the_search_is_a_page(client, notes):
    content = client.get(search_url(), {"query": "notes"}).content.decode()

    assert "<html" in content
    assert "Meeting-Notes.txt" in content


def test_restoring_from_history_gets_the_whole_page(client, notes):
    response = client.get(
        search_url(), {"query": "notes"}, HTTP_HX_HISTORY_RESTORE_REQUEST="true", **HTMX
    )

    assert "<html" in response.content.decode()


# The Watch button.


def watch_url(root):
    return reverse("wiki:plugin", kwargs={"slug": "watch", "article_id": root.article.pk})


def test_the_button_posts_with_htmx(client, root):
    content = client.get(reverse("wiki:get", kwargs={"path": ""})).content.decode()

    assert f'hx-post="{watch_url(root)}"' in content
    assert 'hx-swap="outerHTML"' in content


def test_an_htmx_watch_returns_the_new_button_without_a_message(client, user, root):
    response = client.post(watch_url(root), {"action": "watch", "next": "/wiki/"}, **HTMX)

    assert response.status_code == HTTPStatus.OK
    content = response.content.decode()
    assert 'value="unwatch"' in content
    assert 'name="next" value="/wiki/"' in content
    assert services.is_watching(user, root.article)
    assert not list(get_messages(response.wsgi_request))


def test_an_htmx_unwatch_returns_the_watch_button(client, user, root):
    services.watch(user, root.article)

    response = client.post(watch_url(root), {"action": "unwatch"}, **HTMX)

    assert 'value="watch"' in response.content.decode()
    assert not services.is_watching(user, root.article)


def test_without_htmx_the_button_redirects_with_a_message(client, user, root):
    response = client.post(watch_url(root), {"action": "watch"})

    assert response.status_code == HTTPStatus.FOUND
    [message] = get_messages(response.wsgi_request)
    assert "You are watching Root" in str(message)


# Review fixes.


def test_responses_that_depend_on_htmx_vary_on_it(client, root, notes):
    # Otherwise the browser's cache could serve the results alone for a page load.
    response = client.get(search_url(), {"query": "notes"})

    assert "HX-Request" in response["Vary"]


def test_logged_out_watch_sends_the_browser_to_log_in(root):
    response = Client().post(
        watch_url(root),
        {"action": "watch"},
        HTTP_HX_CURRENT_URL="http://testserver/wiki/",
        **HTMX,
    )

    # Not the login page swapped in for the button: HTMX goes there as a page, and
    # after logging in, back to the article, not to the watch view (which only posts).
    assert response.status_code == HTTPStatus.OK
    assert response["HX-Redirect"] == "/accounts/login/?next=/wiki/"


def test_a_logged_out_htmx_search_sends_the_browser_to_log_in(root):
    response = Client().get(search_url(), {"query": "x"}, **HTMX)

    assert response["HX-Redirect"].startswith("/accounts/login/")


def test_without_htmx_a_logged_out_watch_redirects_as_before(root):
    response = Client().post(watch_url(root), {"action": "watch"})

    assert response.status_code == HTTPStatus.FOUND
    assert response.url.startswith("/accounts/login/")

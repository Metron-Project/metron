"""A revision's changes: worked out on the server, loaded into the history page with HTMX."""

from html.parser import HTMLParser
from http import HTTPStatus

import pytest
from django.urls import reverse

from wiki.core.diff import DiffLine, diff_lines
from wiki.models import ArticleRevision, URLPath

pytestmark = pytest.mark.django_db


# Working out the lines.


def test_an_inserted_line_and_its_context():
    lines = diff_lines("one\ntwo\nthree\n", "one\nnew\ntwo\nthree\n")

    # The insertion, then one unchanged line after it; "one" and "three" are left out.
    assert lines == [DiffLine(None, 2, "new", "insert"), DiffLine(2, 3, "two", "equal")]


def test_a_changed_line_is_a_deletion_and_an_insertion():
    lines = diff_lines("title\nold text\n", "title\nnew text\n")

    assert [(line.kind, line.text) for line in lines] == [
        ("delete", "old text"),
        ("insert", "new text"),
    ]
    assert (lines[0].before, lines[0].after) == (2, None)
    assert (lines[1].before, lines[1].after) == (None, 2)


def test_the_first_revision_is_all_insertions():
    lines = diff_lines("", "a\nb\n")

    assert [(line.after, line.kind) for line in lines] == [(1, "insert"), (2, "insert")]


def test_no_changes():
    assert diff_lines("same\n", "same\n") == []


def test_line_endings_are_not_shown():
    [line] = diff_lines("", "windows line\r\n")

    assert line.text == "windows line"


# The fragment.


@pytest.fixture
def article(db):
    return URLPath.create_root(title="Root", content="first line\n").article


@pytest.fixture
def revision(article):
    revision = ArticleRevision()
    revision.inherit_predecessor(article)
    revision.title = "Renamed"
    revision.content = "first line\nsecond line\n"
    article.add_revision(revision)
    return revision


def diff_url(revision):
    return reverse("wiki:diff", kwargs={"revision_id": revision.pk})


def test_the_fragment_shows_the_changes(client, create_user, revision):
    client.force_login(create_user())

    response = client.get(diff_url(revision))

    content = response.content.decode()
    assert response.status_code == HTTPStatus.OK
    assert '<tr class="insert">' in content
    assert "second line" in content
    assert "Renamed" in content  # The new title.
    assert "<html" not in content  # A fragment, not a page.


def test_a_revision_without_changes(client, create_user, article):
    client.force_login(create_user())
    unchanged = ArticleRevision()
    unchanged.inherit_predecessor(article)
    article.add_revision(unchanged)

    content = client.get(diff_url(unchanged)).content.decode()

    assert "(no changes)" in content
    assert "New title" not in content


def test_only_a_reader_of_the_article_sees_its_changes(client, create_user, article, revision):
    # Before, any revision's changes were shown to anyone who asked for them.
    article.other_read = False
    article.save()
    client.force_login(create_user())

    response = client.get(diff_url(revision))

    assert response.status_code == HTTPStatus.FORBIDDEN


def test_an_unknown_revision(client, create_user):
    client.force_login(create_user())

    response = client.get(reverse("wiki:diff", kwargs={"revision_id": 999999}))

    assert response.status_code == HTTPStatus.NOT_FOUND


# The history page.


def test_the_history_page_loads_changes_when_a_revision_is_opened(client, create_user, revision):
    client.force_login(create_user())

    content = client.get(reverse("wiki:history", kwargs={"path": ""})).content.decode()

    assert f'hx-get="{diff_url(revision)}"' in content
    assert 'hx-trigger="toggle once"' in content
    assert "<details" in content
    # The scripts that fetched and drew the changes are gone.
    assert "diff.js" not in content
    assert "diffview.js" not in content


class FormRadios(HTMLParser):
    """Counts the revision radio buttons inside and outside the page's form."""

    VOID = {"input", "br", "img", "hr", "meta", "link", "source", "wbr"}

    def __init__(self):
        super().__init__()
        self.stack = []
        self.inside = self.outside = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "input" and attrs.get("name") == "revision_id":
            if "form" in self.stack:
                self.inside += 1
            else:
                self.outside += 1
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        # Close up to the matching tag, as a browser does with a stray end tag.
        if tag in self.stack:
            while self.stack.pop() != tag:
                pass


def test_every_revision_is_inside_the_history_form(client, create_user, article, revision):
    # A stray end tag in the revision loop closed the form after the first revisions, so
    # the older ones' radio buttons were outside it, out of reach of Merge and Switch.
    client.force_login(create_user(is_superuser=True))
    for content in ("third\n", "fourth\n"):
        later = ArticleRevision()
        later.inherit_predecessor(article)
        later.content = content
        article.add_revision(later)

    parser = FormRadios()
    parser.feed(client.get(reverse("wiki:history", kwargs={"path": ""})).content.decode())

    assert (parser.inside, parser.outside) == (4, 0)

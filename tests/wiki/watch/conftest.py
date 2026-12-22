"""Fixtures for watching wiki articles."""

import contextlib

import pytest
from django.test import Client

from wiki.models import ArticleRevision, URLPath
from wiki.plugins.attachments.models import Attachment, AttachmentRevision
from wiki.plugins.images.models import Image, ImageRevision
from wiki.plugins.watch import handlers


@pytest.fixture
def client_for():
    def make(user):
        client = Client()
        client.force_login(user)
        return client

    return make


@pytest.fixture
def author(create_user):
    return create_user(username="author")


@pytest.fixture
def editor(create_user):
    return create_user(username="editor")


@pytest.fixture
def root(db):
    return URLPath.create_root(title="Root")


@pytest.fixture
def article(root, author):
    """An article ``author`` created, so watches."""
    return URLPath.create_urlpath(
        root, "guide", title="Editing Guide", content="Be nice.", user=author
    ).article


@pytest.fixture
def on_commit(monkeypatch):
    """Tell watchers at once, as in production, where requests aren't atomic: with no
    transaction, ``on_commit`` runs its callback straight away. (A test runs in one,
    whose commit it never reaches.)
    """
    monkeypatch.setattr(handlers, "on_commit", lambda send: send())


@pytest.fixture(params=["at once", "on commit"])
def committing(request, monkeypatch, django_capture_on_commit_callbacks):
    """A context manager to make a change in, telling watchers at once (as in
    production, see ``on_commit``) or when a surrounding transaction commits.
    """
    if request.param == "at once":
        monkeypatch.setattr(handlers, "on_commit", lambda send: send())
        return contextlib.nullcontext
    return lambda: django_capture_on_commit_callbacks(execute=True)


def add_revision(article, user, **fields):
    """Save a new revision of ``article`` by ``user``, as the wiki's views do."""
    revision = ArticleRevision()
    revision.inherit_predecessor(article)
    revision.user = user
    revision.content = fields.pop("content", f"{revision.content} More.")
    for name, value in fields.items():
        setattr(revision, name, value)
    article.add_revision(revision)
    return revision


def attach(article, user, name="notes.txt"):
    """Attach a new file to ``article``, as the attachment form does."""
    attachment = Attachment(article=article, original_filename=name)
    attachment.save()
    attachment.articles.add(article)
    revision = AttachmentRevision(attachment=attachment, file=f"wiki/{name}", user=user)
    revision.save()
    attachment.current_revision = revision
    attachment.save()
    return attachment


def replace_file(attachment, user):
    """Replace ``attachment``'s file, as the replace view does: saved before it is linked."""
    revision = AttachmentRevision(attachment=attachment, file="wiki/notes-2.txt", user=user)
    revision.save()
    revision.previous_revision = attachment.current_revision
    revision.save()
    attachment.current_revision = revision
    attachment.save()
    return revision


def delete_file(attachment, user):
    """Mark ``attachment`` deleted, as its delete view does."""
    revision = AttachmentRevision(
        attachment=attachment,
        file=attachment.current_revision.file,
        previous_revision=attachment.current_revision,
        deleted=True,
        user=user,
    )
    revision.save()
    attachment.current_revision = revision
    attachment.save()
    return revision


def add_image(article, user):
    """Add an image to ``article``, as the images sidebar does."""
    image = Image(article=article)
    image.add_revision(ImageRevision(user=user), save=True)
    return image

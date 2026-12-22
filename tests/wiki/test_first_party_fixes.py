"""Behaviour changed while bringing the wiki up to the project's lint rules."""

import io
import zipfile

import pytest
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory

from wiki.models import Article, ArticleRevision, URLPath
from wiki.plugins.attachments import settings as attachment_settings
from wiki.plugins.attachments.forms import AttachmentArchiveForm
from wiki.plugins.attachments.models import OBSCURED_DIR_LENGTH, Attachment
from wiki.plugins.images.models import Image, ImageRevision
from wiki.templatetags.wiki_tags import get_content_snippet

pytestmark = pytest.mark.django_db


# Search result excerpts.


def test_a_snippet_highlights_the_keyword():
    snippet = get_content_snippet("<p>The quick brown fox jumps over the lazy dog.</p>", "fox")

    assert snippet == "The quick brown <strong>fox</strong> jumps over the lazy dog."


def test_a_snippet_is_escaped_before_it_is_highlighted():
    # Rendered (sanitized) HTML shows a literal tag as entities: it stays text.
    content = "<p>Use &lt;script&gt;alert(1)&lt;/script&gt; with care, said the fox.</p>"

    snippet = get_content_snippet(content, "fox")

    assert "<script>" not in snippet
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in snippet
    assert "<strong>fox.</strong>" in snippet


def test_a_snippet_keeps_entities_readable():
    snippet = get_content_snippet("<p>Salt &amp; pepper for the fox.</p>", "fox")

    # Unescaped, then escaped once: not "&amp;amp;".
    assert "Salt &amp; pepper" in snippet


# Programming errors raise ValueError, not AssertionError.


def test_adding_a_revision_to_an_unsaved_article_without_saving_is_refused():
    with pytest.raises(ValueError, match="save=True"):
        Article().add_revision(ArticleRevision(title="x"), save=False)


def test_adding_a_revision_to_an_unsaved_plugin_without_saving_is_refused():
    with pytest.raises(ValueError, match="save=True"):
        Image().add_revision(ImageRevision(), save=False)


def test_deleting_an_article_path_with_children_is_refused():
    root = URLPath.create_root(title="Root")
    parent = URLPath.create_urlpath(root, "parent", title="Parent")
    URLPath.create_urlpath(parent, "child", title="Child")

    with pytest.raises(ValueError, match="children"):
        parent.delete()


# Unzipping an archive into attachments.


def test_an_archive_is_unzipped_into_attachments(create_user, settings, tmp_path, monkeypatch):
    settings.MEDIA_ROOT = tmp_path
    # The form checks the extension before it knows to unzip (clean_file runs before
    # unzip_archive is cleaned), so the archive's own extension must be allowed.
    monkeypatch.setattr(attachment_settings, "FILE_EXTENSIONS", ["txt", "zip"])
    article = URLPath.create_root(title="Root").article
    moderator = create_user()
    moderator.user_permissions.add(
        Permission.objects.get(
            content_type=ContentType.objects.get_for_model(Article), codename="moderate"
        )
    )
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("one.txt", "first")
        zipped.writestr("two.txt", "second")
    request = RequestFactory().post("/")
    request.user = moderator
    form = AttachmentArchiveForm(
        {"description": "Notes", "unzip_archive": "on"},
        {"file": SimpleUploadedFile("notes.zip", archive.getvalue())},
        article=article,
        request=request,
    )

    assert form.is_valid(), form.errors
    revisions = form.save()

    assert sorted(Attachment.objects.values_list("original_filename", flat=True)) == [
        "one.txt",
        "two.txt",
    ]
    contents = sorted(revision.file.read() for revision in revisions)
    assert contents == [b"first", b"second"]
    # Stored under an obscured folder, a uuid4's hex.
    assert len(revisions[0].file.name.split("/")[-2]) == OBSCURED_DIR_LENGTH

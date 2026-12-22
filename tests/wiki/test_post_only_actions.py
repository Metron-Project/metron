"""What changes an article, or its images, is done by POST only: a link, or a page that
prefetches one, can't do it."""

import pytest
from django.urls import reverse

from wiki.core.plugins import registry as plugin_registry
from wiki.models import ArticleRevision, URLPath
from wiki.plugins.images.models import Image, ImageRevision
from wiki.views.article import Settings

pytestmark = pytest.mark.django_db


def add_revision(article, content, **fields):
    revision = ArticleRevision()
    revision.inherit_predecessor(article)
    revision.content = content
    for name, value in fields.items():
        setattr(revision, name, value)
    article.add_revision(revision)
    return revision


@pytest.fixture
def older(wiki_child):
    """The child article's first revision, before a later edit."""
    first = wiki_child.article.current_revision
    add_revision(wiki_child.article, "Edited content.")
    return first


@pytest.fixture
def image(wiki_child, wiki_user):
    image = Image(article=wiki_child.article)
    image.add_revision(ImageRevision(user=wiki_user), save=True)
    return image


# Switching to a revision


def switch_url(urlpath, revision):
    kwargs = {"path": urlpath.path, "revision_id": revision.pk}
    return reverse("wiki:change_revision", kwargs=kwargs)


def test_switching_revision_by_get_is_refused(logged_in_client, wiki_child, older):
    response = logged_in_client.get(switch_url(wiki_child, older))

    assert response.status_code == 405
    wiki_child.article.refresh_from_db()
    assert wiki_child.article.current_revision != older


def test_switching_revision_by_post_goes_back_to_the_paths_history(
    logged_in_client, wiki_child, older
):
    response = logged_in_client.post(switch_url(wiki_child, older))

    wiki_child.article.refresh_from_db()
    assert wiki_child.article.current_revision == older
    assert response.url == reverse("wiki:history", kwargs={"path": wiki_child.path})


# Merging a revision


def merge_url(urlpath, revision, preview=False):
    name = "wiki:merge_revision_preview" if preview else "wiki:merge_revision"
    if preview:
        kwargs = {"article_id": urlpath.article.pk, "revision_id": revision.pk}
    else:
        kwargs = {"path": urlpath.path, "revision_id": revision.pk}
    return reverse(name, kwargs=kwargs)


def test_merging_by_get_is_refused(logged_in_client, wiki_child, older):
    count = ArticleRevision.objects.count()

    response = logged_in_client.get(merge_url(wiki_child, older))

    assert response.status_code == 405
    assert ArticleRevision.objects.count() == count


def test_merging_by_post_makes_a_revision_and_goes_back_to_the_paths_editor(
    logged_in_client, wiki_child, older
):
    current = wiki_child.article.current_revision

    response = logged_in_client.post(merge_url(wiki_child, older))

    wiki_child.article.refresh_from_db()
    merged = wiki_child.article.current_revision
    assert merged.previous_revision == current
    assert "Merge between revision" in merged.automatic_log
    assert response.url == reverse("wiki:edit", kwargs={"path": wiki_child.path})


def test_a_merge_preview_is_by_get_only(logged_in_client, wiki_child, older):
    url = merge_url(wiki_child, older, preview=True)
    count = ArticleRevision.objects.count()

    assert logged_in_client.get(url).status_code == 200
    assert logged_in_client.post(url).status_code == 405
    assert ArticleRevision.objects.count() == count


def test_the_history_page_posts_its_changes(logged_in_client, wiki_child, older):
    content = logged_in_client.get(
        reverse("wiki:history", kwargs={"path": wiki_child.path})
    ).content.decode()

    assert '<form method="post">' in content
    assert "csrfmiddlewaretoken" in content
    assert 'type="submit" class="button is-link switch-to-revision" disabled' in content
    assert 'type="submit" class="button is-link merge-revision-commit" disabled' in content


# Restoring a deleted article


@pytest.fixture
def deleted(wiki_child):
    add_revision(wiki_child.article, wiki_child.article.current_revision.content, deleted=True)
    return wiki_child


def deleted_url(urlpath):
    return reverse("wiki:deleted", kwargs={"path": urlpath.path})


def test_restoring_by_get_is_refused(logged_in_client, deleted):
    response = logged_in_client.get(deleted_url(deleted) + "?restore=1")

    assert response.status_code == 200
    deleted.article.refresh_from_db()
    assert deleted.article.current_revision.deleted


def test_restoring_by_post(logged_in_client, deleted):
    response = logged_in_client.post(deleted_url(deleted), {"restore": "1"})

    deleted.article.refresh_from_db()
    assert not deleted.article.current_revision.deleted
    assert response.url == reverse("wiki:get", kwargs={"path": deleted.path})


def test_the_deleted_page_posts_its_restore(logged_in_client, deleted):
    content = logged_in_client.get(deleted_url(deleted)).content.decode()

    assert 'name="restore" value="1"' in content
    assert "?restore=1" not in content


# The images plugin


def image_url(name, urlpath, image, **kwargs):
    return reverse(name, kwargs={"path": urlpath.path, "image_id": image.pk, **kwargs})


def test_removing_an_image_by_get_is_refused(logged_in_client, wiki_child, image):
    response = logged_in_client.get(image_url("wiki:images_delete", wiki_child, image))

    assert response.status_code == 405
    image.refresh_from_db()
    assert not image.current_revision.deleted


def test_removing_and_restoring_an_image_by_post(logged_in_client, wiki_child, image):
    logged_in_client.post(image_url("wiki:images_delete", wiki_child, image))
    image.refresh_from_db()
    assert image.current_revision.deleted

    restore = image_url("wiki:images_restore", wiki_child, image)
    assert logged_in_client.get(restore).status_code == 405
    logged_in_client.post(restore)
    image.refresh_from_db()
    assert not image.current_revision.deleted


def test_reverting_an_image_is_by_post_only(logged_in_client, wiki_child, image):
    first = image.current_revision
    logged_in_client.post(image_url("wiki:images_delete", wiki_child, image))
    url = image_url("wiki:images_set_revision", wiki_child, image, rev_id=first.pk)

    assert logged_in_client.get(url).status_code == 405
    image.refresh_from_db()
    assert image.current_revision_id != first.pk

    logged_in_client.post(url)
    image.refresh_from_db()
    assert image.current_revision_id == first.pk


# Smaller fixes


def test_settings_forms_leave_the_registry_and_form_classes_alone(
    rf, wiki_root, wiki_user, monkeypatch
):
    class Late:
        settings_order = 9

    class Early:
        settings_order = 1

    shared = [Late, Early]
    monkeypatch.setattr(plugin_registry, "_settings_forms", shared)
    view = Settings()
    view.request = rf.get("/")
    view.request.user = wiki_user
    view.article = wiki_root.article

    pairs = view.get_form_classes()

    assert [form_class for _action, form_class in pairs][-2:] == [Early, Late]
    assert len({action for action, _form_class in pairs}) == len(pairs)
    assert shared == [Late, Early]
    assert not hasattr(Late, "action")
    assert not hasattr(Early, "action")


def test_urlpath_manager_select_related_common(wiki_child):
    assert wiki_child in URLPath.objects.select_related_common()

"""The wiki's pages without jQuery: native HTML and a little plain JavaScript instead."""

import pytest
from django.urls import reverse

from wiki.models import ArticleRevision, URLPath

pytestmark = pytest.mark.django_db


@pytest.fixture
def root(db):
    return URLPath.create_root(title="Root", content="x")


@pytest.fixture
def client(client, create_user):
    client.force_login(create_user())
    return client


# Moving an article: a select of pages, not a scripted dropdown.


@pytest.fixture
def tree(root):
    """Root > Section > (Page > Child), and Root > Other."""
    section = URLPath.create_urlpath(root, "section", title="Section")
    page = URLPath.create_urlpath(section, "page", title="Page")
    child = URLPath.create_urlpath(page, "child", title="Child")
    other = URLPath.create_urlpath(root, "other", title="Other")
    return {"root": root, "section": section, "page": page, "child": child, "other": other}


def move_url(path):
    return reverse("wiki:move", kwargs={"path": path.path})


def test_the_destination_is_a_select_of_pages_indented_by_depth(client, tree):
    response = client.get(move_url(tree["page"]))

    form = response.context["form"]
    choices = form.fields["destination"].widget.choices
    labels = {pk: label for pk, label in choices}
    assert labels[tree["root"].pk] == "Root"
    assert labels[tree["section"].pk] == "\u00a0" * 4 + "Section"
    # Not the page itself, nor anything below it.
    assert tree["page"].pk not in labels
    assert tree["child"].pk not in labels
    assert tree["other"].pk in labels
    # Where it is now: its parent and its slug.
    assert form.initial == {"destination": tree["section"].pk, "slug": "page"}
    content = response.content.decode()
    assert '<span class="select' in content
    assert "dest_selector" not in content


def test_moving_with_the_select(client, tree):
    client.post(
        move_url(tree["page"]),
        {"destination": tree["other"].pk, "slug": "page"},
    )

    tree["page"].refresh_from_db()
    assert tree["page"].parent == tree["other"]


# The editor's sidebar: native <details>, not scripted toggles.


def test_the_sidebar_panels_are_details(client, root):
    content = client.get(reverse("wiki:edit", kwargs={"path": ""})).content.decode()

    assert '<details class="box wiki-sidebar-panel"' in content
    assert "card-toggle" not in content


def test_the_images_sidebar_inserts_without_jquery(client, root):
    content = client.get(reverse("wiki:edit", kwargs={"path": ""})).content.decode()

    assert 'onclick="wikiImages.insert()"' in content
    assert "javascript:void" not in content
    assert "insertAtCaret" not in content


# Review fixes.


def test_creating_the_root_article_loads_jquery_before_markitup(client, create_user):
    # With no root article yet; the page used to add the editor without jQuery.
    client.force_login(create_user(is_superuser=True, is_staff=True))

    content = client.get(reverse("wiki:root_create")).content.decode()

    assert content.index("wiki/js/jquery-3.6.0.min.js") < content.index("jquery.markitup.js")


def test_the_history_modals_close_from_their_backdrop(client, root):
    content = client.get(reverse("wiki:history", kwargs={"path": ""})).content.decode()

    backdrop = '<div class="modal-background" onclick="wikiHistory.close(this)"></div>'
    assert content.count(backdrop) == 2


@pytest.fixture
def restricted(tree):
    """A page the moving user may read but not write to."""
    other = tree["other"].article
    other.other_write = False
    other.save()
    return tree["other"]


def test_only_pages_the_user_may_write_to_are_destinations(client, tree, restricted):
    response = client.get(move_url(tree["page"]))

    labels = dict(response.context["form"].fields["destination"].widget.choices)
    assert restricted.pk not in labels
    assert tree["section"].pk in labels


def test_a_destination_the_user_may_not_write_to_is_refused(client, tree, restricted):
    response = client.post(
        move_url(tree["page"]), {"destination": restricted.pk, "slug": "page"}, follow=True
    )

    tree["page"].refresh_from_db()
    assert tree["page"].parent == tree["section"]
    assert "You may not move this article there." in response.content.decode()


# Second review.


def delete(path):
    revision = ArticleRevision()
    revision.inherit_predecessor(path.article)
    revision.deleted = True
    path.article.add_revision(revision)


def test_renaming_keeps_a_parent_the_user_may_not_write_to(client, tree):
    section = tree["section"].article
    section.other_write = False
    section.save()

    response = client.get(move_url(tree["page"]))
    labels = dict(response.context["form"].fields["destination"].widget.choices)
    assert tree["section"].pk in labels  # Selected, so a rename keeps it there.

    client.post(move_url(tree["page"]), {"destination": tree["section"].pk, "slug": "renamed"})

    tree["page"].refresh_from_db()
    assert (tree["page"].parent, tree["page"].slug) == (tree["section"], "renamed")


def test_deleted_pages_are_not_destinations(client, tree):
    below = URLPath.create_urlpath(tree["other"], "below", title="Below")
    delete(tree["other"])

    response = client.get(move_url(tree["page"]))

    labels = dict(response.context["form"].fields["destination"].widget.choices)
    # Nor one under a deleted page: the article would count as deleted too.
    assert tree["other"].pk not in labels
    assert below.pk not in labels
    assert tree["root"].pk in labels


def test_a_deleted_destination_is_refused(client, tree):
    delete(tree["other"])

    response = client.post(
        move_url(tree["page"]), {"destination": tree["other"].pk, "slug": "page"}, follow=True
    )

    tree["page"].refresh_from_db()
    assert tree["page"].parent == tree["section"]
    assert "You may not move this article there." in response.content.decode()

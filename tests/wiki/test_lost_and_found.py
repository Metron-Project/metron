"""Deleting an article moves its children, with all below them, to "lost and found" (made
once, when first needed); purging an article deletes them along with it."""

import pytest
from django.urls import reverse

from wiki.conf import settings as wiki_settings
from wiki.models import Article, URLPath

pytestmark = pytest.mark.django_db


def assert_tree_is_consistent():
    """Each urlpath's children lie inside its (lft, rght) range, in order, without
    overlapping, one level down: what moving nodes about with stale positions breaks.
    (Gaps are fine: a delete by cascade leaves them, and mptt's queries don't mind.)
    """
    nodes = list(URLPath.objects.all())
    for node in nodes:
        position = node.lft + 1
        children = sorted((n for n in nodes if n.parent_id == node.pk), key=lambda n: n.lft)
        for child in children:
            assert child.tree_id == node.tree_id, child
            assert child.level == node.level + 1, child
            assert position <= child.lft < child.rght < node.rght, child
            position = child.rght + 1


def slugs_below(urlpath):
    return sorted(u.slug for u in URLPath.objects.get(pk=urlpath.pk).get_descendants())


def lost_and_found():
    return URLPath.objects.get(slug=wiki_settings.LOST_AND_FOUND_SLUG)


@pytest.fixture
def heroes(wiki_root):
    """``heroes/``, with ``batman/`` (and ``robin/`` below it) and ``zatanna/``."""
    heroes = URLPath.create_urlpath(wiki_root, "heroes", title="Heroes")
    batman = URLPath.create_urlpath(heroes, "batman", title="Batman")
    URLPath.create_urlpath(batman, "robin", title="Robin")
    URLPath.create_urlpath(heroes, "zatanna", title="Zatanna")
    return heroes


@pytest.fixture
def villains(wiki_root):
    villains = URLPath.create_urlpath(wiki_root, "villains", title="Villains")
    URLPath.create_urlpath(villains, "joker", title="Joker")
    return villains


def test_deleting_an_article_moves_its_children_to_lost_and_found(wiki_root, heroes):
    heroes.article.delete()

    lost = lost_and_found()
    assert lost.parent == wiki_root
    assert not lost.article.other_read
    assert slugs_below(lost) == ["batman", "robin", "zatanna"]
    assert URLPath.get_by_path(f"{wiki_settings.LOST_AND_FOUND_SLUG}/batman/robin/")
    assert not URLPath.objects.filter(slug="heroes").exists()
    assert_tree_is_consistent()


def test_later_deletions_use_the_same_lost_and_found(heroes, villains):
    heroes.article.delete()
    villains.article.delete()

    assert URLPath.objects.filter(slug=wiki_settings.LOST_AND_FOUND_SLUG).count() == 1
    assert slugs_below(lost_and_found()) == ["batman", "joker", "robin", "zatanna"]
    assert_tree_is_consistent()


def test_deleting_articles_together_moves_all_their_children(heroes, villains):
    # As the admin's "delete selected" does.
    Article.objects.filter(pk__in=[heroes.article.pk, villains.article.pk]).delete()

    assert slugs_below(lost_and_found()) == ["batman", "joker", "robin", "zatanna"]
    assert_tree_is_consistent()


def test_deleting_a_parent_and_its_child_together_keeps_the_grandchild(heroes):
    batman = URLPath.objects.get(slug="batman")

    Article.objects.filter(pk__in=[heroes.article.pk, batman.article.pk]).delete()

    assert slugs_below(lost_and_found()) == ["robin", "zatanna"]
    assert_tree_is_consistent()


def test_deleting_an_article_from_the_admin_moves_its_children(admin_client, heroes):
    url = reverse("admin:wiki_article_delete", args=[heroes.article.pk])

    admin_client.post(url, {"post": "yes"})

    assert not Article.objects.filter(pk=heroes.article.pk).exists()
    assert slugs_below(lost_and_found()) == ["batman", "robin", "zatanna"]
    assert_tree_is_consistent()


def test_deleting_a_leaf_makes_no_lost_and_found(heroes):
    URLPath.objects.get(slug="zatanna").article.delete()

    assert not URLPath.objects.filter(slug=wiki_settings.LOST_AND_FOUND_SLUG).exists()
    assert_tree_is_consistent()


def test_deleting_lost_and_found_moves_its_children_to_the_root(wiki_root, heroes):
    heroes.article.delete()

    lost_and_found().article.delete()

    assert sorted(u.slug for u in URLPath.objects.get(pk=wiki_root.pk).get_children()) == [
        "batman",
        "zatanna",
    ]
    assert_tree_is_consistent()


def test_purging_an_article_deletes_its_children_too(client, wiki_moderator, test_password, heroes):
    client.login(username=wiki_moderator.username, password=test_password)

    client.post(
        reverse("wiki:delete", kwargs={"path": heroes.path}),
        {"confirm": "on", "purge": "on", "revision": heroes.article.current_revision.pk},
    )

    assert not URLPath.objects.filter(slug__in=["heroes", "batman", "robin", "zatanna"]).exists()
    assert not URLPath.objects.filter(slug=wiki_settings.LOST_AND_FOUND_SLUG).exists()
    assert_tree_is_consistent()


def test_deleting_lost_and_found_with_another_article_sends_all_to_the_root(wiki_root, heroes):
    heroes.article.delete()
    # Made after lost and found, so its urlpath comes after it: lost and found is
    # rehomed first, and mustn't then be where the other article's children go.
    gotham = URLPath.create_urlpath(wiki_root, "gotham", title="Gotham")
    URLPath.create_urlpath(gotham, "joker", title="Joker")

    Article.objects.filter(pk__in=[lost_and_found().article.pk, gotham.article.pk]).delete()

    assert not URLPath.objects.filter(slug=wiki_settings.LOST_AND_FOUND_SLUG).exists()
    assert sorted(u.slug for u in URLPath.objects.get(pk=wiki_root.pk).get_children()) == [
        "batman",
        "joker",
        "zatanna",
    ]
    assert URLPath.get_by_path("batman/robin/")
    assert_tree_is_consistent()


def test_a_child_whose_slug_is_taken_in_lost_and_found_gets_a_free_one(wiki_root, heroes):
    heroes.article.delete()
    gotham = URLPath.create_urlpath(wiki_root, "gotham", title="Gotham")
    URLPath.create_urlpath(gotham, "batman", title="Batman of Gotham")

    gotham.article.delete()

    below = {u.slug: u for u in lost_and_found().get_children()}
    assert sorted(below) == ["batman", "batman-1", "zatanna"]
    assert below["batman"].article.current_revision.title == "Batman"
    assert below["batman-1"].article.current_revision.title == "Batman of Gotham"
    assert_tree_is_consistent()


def test_a_child_whose_slug_is_taken_at_the_root_gets_a_free_one(wiki_root, heroes):
    heroes.article.delete()
    URLPath.create_urlpath(wiki_root, "batman", title="Another Batman")
    URLPath.create_urlpath(wiki_root, "batman-1", title="Yet another Batman")

    lost_and_found().article.delete()

    slugs = sorted(u.slug for u in URLPath.objects.get(pk=wiki_root.pk).get_children())
    assert slugs == ["batman", "batman-1", "batman-2", "zatanna"]
    assert URLPath.get_by_path("batman-2/robin/")
    assert_tree_is_consistent()


def test_a_free_slug_still_fits(wiki_root):
    long = "b" * URLPath.SLUG_MAX_LENGTH
    parent = URLPath.create_urlpath(wiki_root, "parent", title="Parent")
    URLPath.create_urlpath(parent, long, title="Long")
    URLPath.create_urlpath(wiki_root, long, title="Long at the root")
    parent.article.delete()
    lost = lost_and_found()
    stray = URLPath.create_urlpath(wiki_root, "stray", title="Stray")
    URLPath.create_urlpath(stray, long, title="Long again")

    stray.article.delete()

    slugs = sorted(u.slug for u in URLPath.objects.get(pk=lost.pk).get_children())
    assert slugs == [f"{'b' * (URLPath.SLUG_MAX_LENGTH - 2)}-1", long]
    assert all(len(slug) <= URLPath.SLUG_MAX_LENGTH for slug in slugs)


def test_slugs_that_differ_only_in_case_count_as_taken(wiki_root, heroes):
    # Paths are looked up ignoring case, so "Batman" beside "batman" would be ambiguous.
    heroes.article.delete()
    gotham = URLPath.create_urlpath(wiki_root, "gotham", title="Gotham")
    URLPath.create_urlpath(gotham, "Batman", title="Batman of Gotham")

    gotham.article.delete()

    assert sorted(u.slug for u in lost_and_found().get_children()) == [
        "Batman-1",
        "batman",
        "zatanna",
    ]
    assert URLPath.get_by_path(f"{wiki_settings.LOST_AND_FOUND_SLUG}/batman-1/")


def test_with_case_sensitive_urls_only_the_same_slug_is_taken(wiki_root, heroes, monkeypatch):
    monkeypatch.setattr(wiki_settings, "URL_CASE_SENSITIVE", True)
    heroes.article.delete()
    gotham = URLPath.create_urlpath(wiki_root, "gotham", title="Gotham")
    URLPath.create_urlpath(gotham, "Batman", title="Batman of Gotham")

    gotham.article.delete()

    assert sorted(u.slug for u in lost_and_found().get_children()) == [
        "Batman",
        "batman",
        "zatanna",
    ]

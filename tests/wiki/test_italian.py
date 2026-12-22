"""The wiki in Italian (its strings are in the project's catalog)."""

import pytest
from django.urls import reverse

from wiki.models import URLPath

pytestmark = pytest.mark.django_db


@pytest.fixture
def italian(client, create_user):
    client.force_login(create_user())
    client.cookies["django_language"] = "it"
    return client


def test_an_article_page_is_in_italian(italian):
    URLPath.create_root(title="Root")

    content = italian.get(reverse("wiki:get", kwargs={"path": ""})).content.decode()

    # The article menu: View, Edit and Changes.
    for label in (">Visualizza<", ">Modifica<", ">Modifiche<"):
        assert label in "".join(content.split())


@pytest.mark.parametrize(
    ("children", "expected"),
    [
        (1, "In questo livello è presente <strong>1 articolo</strong>."),
        (2, "In questo livello sono presenti <strong>2 articoli</strong>."),
    ],
)
def test_the_listing_counts_articles_in_italian(italian, children, expected):
    root = URLPath.create_root(title="Root")
    for n in range(children):
        URLPath.create_urlpath(root, f"page-{n}", title=f"Page {n}")

    response = italian.get(reverse("wiki:dir", kwargs={"path": ""}))

    assert expected in " ".join(response.content.decode().split())

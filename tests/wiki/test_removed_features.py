"""What the wiki no longer has: its own accounts, the links plugin, and the plugins it never
installed."""

import importlib

import pytest
from django.core.management import CommandError, call_command
from django.template.loader import render_to_string
from django.urls import NoReverseMatch, reverse

from wiki.core.plugins import registry


@pytest.mark.parametrize(
    "name", ["wiki:login", "wiki:logout", "wiki:signup", "wiki:profile_update"]
)
def test_the_wiki_has_no_accounts_of_its_own(name):
    with pytest.raises(NoReverseMatch):
        reverse(name)


def test_the_links_plugin_is_gone():
    assert not any(plugin.slug == "links" for plugin in registry.get_plugins().values())


@pytest.mark.parametrize("plugin", ["editsection", "globalhistory", "help", "pymdown", "redlinks"])
def test_the_plugins_never_installed_are_gone(plugin):
    # None was in INSTALLED_APPS, so none ever ran.
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(f"wiki.plugins.{plugin}")


def test_the_anonymous_notice_links_to_the_sites_own_accounts():
    # It linked to the wiki's login and signup, which aren't there, so it offered none.
    content = render_to_string("wiki/includes/anonymous_blocked.html")

    assert f'href="{reverse("login")}"' in content
    assert f'href="{reverse("signup")}"' in content


def test_the_old_digest_command_is_gone():
    with pytest.raises(CommandError, match="Unknown command"):
        call_command("send_review_digests")

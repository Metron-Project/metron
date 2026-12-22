"""What the wiki no longer has: the links plugin."""

from wiki.core.plugins import registry


def test_the_links_plugin_is_gone():
    assert not any(plugin.slug == "links" for plugin in registry.get_plugins().values())

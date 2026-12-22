"""Each wiki plugin's templates are its own: none is hidden behind a copy elsewhere."""

from pathlib import Path

import pytest
from django.apps import apps
from django.template.loader import get_template


def plugin_templates():
    for config in apps.get_app_configs():
        if not config.name.startswith("wiki.plugins."):
            continue
        folder = Path(config.path) / "templates"
        for template in folder.rglob("*.html"):
            yield str(template.relative_to(folder)), template


@pytest.mark.parametrize(
    ("name", "path"), list(plugin_templates()), ids=lambda value: str(value)[-60:]
)
def test_no_plugin_template_is_shadowed(name, path):
    # Django loads the first template it finds by name: a copy in wiki/templates, say,
    # would quietly be the one used.
    assert Path(get_template(name).origin.name) == path

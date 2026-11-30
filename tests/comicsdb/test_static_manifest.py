"""Production serves static files under hashed names looked up in a manifest.

A file that is referenced but missing from the manifest is a server error there, while
development serves it (or 404s) quietly, so check both halves here.
"""

import re

from django.contrib.staticfiles.storage import staticfiles_storage
from django.core.management import call_command

# Literal paths given to {% static %}, or passed to card_grid.html as default_image.
STATIC_REFERENCE = re.compile(r"""(?:\{%\s*static\s+|default_image=)["']([^"']+)["']""")


def test_templates_only_reference_collectable_static_files(settings, tmp_path):
    settings.STATIC_ROOT = tmp_path
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"},
    }
    # Fails if a stylesheet or script points at a file that doesn't exist.
    call_command("collectstatic", interactive=False, verbosity=0)

    templates = [
        path
        for folder in settings.BASE_DIR.iterdir()
        if folder.is_dir() and not folder.name.startswith(".")
        for path in folder.rglob("*.html")
        if "templates" in path.parts
    ]
    references = {ref for path in templates for ref in STATIC_REFERENCE.findall(path.read_text())}

    assert "site/css/base.css" in references
    missing = references - set(staticfiles_storage.hashed_files)
    assert not missing

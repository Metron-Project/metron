from django.apps import apps
from django.core.checks import Error
from django.template import Engine


class Tags:
    required_installed_apps = "required_installed_apps"
    context_processors = "context_processors"


REQUIRED_INSTALLED_APPS = (
    # module name, package name, error code
    ("mptt", "django-mptt", "E001"),
    ("sekizai", "django-sekizai", "E002"),
    ("django.contrib.humanize", "django.contrib.humanize", "E003"),
    ("django.contrib.contenttypes", "django.contrib.contenttypes", "E004"),
    ("django.contrib.sites", "django.contrib.sites", "E005"),
)

REQUIRED_CONTEXT_PROCESSORS = (
    # context processor name, error code
    ("django.contrib.auth.context_processors.auth", "E007"),
    ("django.template.context_processors.request", "E008"),
    ("sekizai.context_processors.sekizai", "E009"),
)


def check_for_required_installed_apps(app_configs, **kwargs):
    errors = []
    for app in REQUIRED_INSTALLED_APPS:
        if not apps.is_installed(app[0]):
            errors.append(
                Error(
                    f"needs {app[1]} in INSTALLED_APPS",
                    id=f"wiki.{app[2]}",
                )
            )
    return errors


def check_for_context_processors(app_configs, **kwargs):
    errors = []
    # Pattern from django.contrib.admin.checks
    try:
        default_template_engine = Engine.get_default()
    except Exception:  # noqa: BLE001, S110
        # Skip this non-critical check:
        # 1. if the user has a non-trivial TEMPLATES setting and Django
        #    can't find a default template engine
        # 2. if anything goes wrong while loading template engines, in
        #    order to avoid raising an exception from a confusing location
        # Catching ImproperlyConfigured suffices for 1. but 2. requires
        # catching all exceptions.
        pass
    else:
        context_processors = default_template_engine.context_processors
        for context_processor in REQUIRED_CONTEXT_PROCESSORS:
            if context_processor[0] not in context_processors:
                errors.append(
                    Error(
                        f"needs {context_processor[0]}"
                        " in TEMPLATES[*]['OPTIONS']['context_processors']",
                        id=f"wiki.{context_processor[1]}",
                    )
                )
    return errors

# ruff: noqa: PLC0415
"""Shared fixtures for all tests."""

import uuid
from unittest.mock import patch

import pytest
from django.conf import settings
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.core.management import call_command
from django.utils import translation
from rest_framework.throttling import SimpleRateThrottle

from comicsdb.models import Credits, Imprint, Universe
from comicsdb.models.arc import Arc
from comicsdb.models.character import Character
from comicsdb.models.creator import Creator
from comicsdb.models.issue import Issue
from comicsdb.models.publisher import Publisher
from comicsdb.models.series import Series, SeriesType
from comicsdb.models.team import Team
from users.models import CustomUser

NUMBER_OF_ISSUES = 35


@pytest.fixture(autouse=True)
def run_cache_bumps_immediately():
    """bump_model_version() defers its bump to transaction.on_commit, but
    pytest-django wraps each test in a transaction that's rolled back, never
    committed -- so deferred bumps would never fire. Run them inline instead,
    matching production's autocommit behavior for writes outside an explicit
    transaction. Tests of the deferral itself re-patch the real on_commit."""
    with patch("api.cache.on_commit", lambda func, *args, **kwargs: func()):
        yield


@pytest.fixture(autouse=True)
def reset_active_language():
    """Start each test in the default language. LocaleMiddleware activates a
    request's language (e.g. from Accept-Language: it) on the thread and leaves
    it active, so without this a later test on the same xdist worker that
    compares English messages fails depending on how tests were distributed."""
    translation.activate(settings.LANGUAGE_CODE)
    yield
    translation.activate(settings.LANGUAGE_CODE)


@pytest.fixture(autouse=True)
def block_pushover():
    """Never send real Pushover notifications from tests. Callers import
    send_pushover by name, so each import site is patched; tests that assert on
    it re-patch the same target, and the inner patch takes precedence."""
    with (
        patch("users.utils.send_pushover"),
        patch("users.views.send_pushover"),
        patch("users.management.commands.sync_opencollective_donors.send_pushover"),
        patch("api.management.commands.notify_throttled_clients.send_pushover"),
    ):
        yield


@pytest.fixture(autouse=True)
def isolated_login_throttle():
    """Give each test its own failed-login counters. Tests share the real Redis
    cache, so otherwise wrong-password attempts from the test client's fixed IP
    would add up across tests (and runs) until logins start being refused."""
    with patch("users.login_throttle.KEY_PREFIX", f"login_fail:test:{uuid.uuid4().hex}"):
        yield


@pytest.fixture(autouse=True)
def isolated_upload_throttle():
    """Give each test its own heggra upload counters. They're keyed by user pk in the
    shared Redis cache, and pks repeat across xdist workers and runs."""
    with patch("metron.heggra_urls.KEY_PREFIX", f"heggra_upload:test:{uuid.uuid4().hex}"):
        yield


@pytest.fixture(autouse=True)
def isolated_statistics_cache():
    """Give each test its own statistics cache keys, and delete them afterwards. The page
    caches counts from the test database in the shared Redis cache, where other xdist
    workers (each with its own database) and the local dev server would otherwise read
    them."""
    written = []

    class RecordingCache:
        """The cache, noting each key the statistics page sets so it can be removed."""

        def __getattr__(self, name):
            return getattr(cache, name)

        def set(self, key, *args, **kwargs):
            written.append(key)
            return cache.set(key, *args, **kwargs)

    with (
        patch("comicsdb.views.statistics.CACHE_PREFIX", f"statistics:test:{uuid.uuid4().hex}:"),
        patch("comicsdb.views.statistics.cache", RecordingCache()),
    ):
        yield
    # Don't leave them in the shared cache (also the dev server's) until they expire.
    cache.delete_many(written)


CLEAN_EMAIL_VERDICT = {
    "disposable": False,
    "spam": False,
    "relay_domain": False,
    "mx": True,
    "suggested_domain": None,
}


@pytest.fixture(autouse=True)
def isolated_usercheck():
    """Keep tests off the real UserCheck API, and give each test its own verdict
    cache, alert flag and credit status in the shared Redis cache. Forms see a clean verdict for
    any address not caught by the local blocklists; tests that need another verdict
    re-patch users.forms.check_email_domain, and the inner patch takes precedence."""
    suffix = uuid.uuid4().hex
    with (
        patch("users.utils.CACHE_PREFIX", f"usercheck:test:{suffix}"),
        patch("users.utils.ALERT_KEY", f"usercheck:alerted:test:{suffix}"),
        patch("users.utils.CREDITS_KEY", f"usercheck:has_credits:test:{suffix}"),
        patch("users.forms.check_email_domain", return_value=CLEAN_EMAIL_VERDICT),
    ):
        yield


@pytest.fixture(autouse=True)
def isolated_api_throttle():
    """Give each test its own DRF throttle history. It's keyed by user pk in the
    shared Redis cache, and pks repeat across xdist workers (each has its own test
    database) and across runs, so without this one test's requests -- e.g. one that
    deliberately exhausts the burst limit -- can get an unrelated test a 429."""
    cache_format = f"throttle_test_{uuid.uuid4().hex}_%(scope)s_%(ident)s"
    with patch.object(SimpleRateThrottle, "cache_format", cache_format):
        yield


@pytest.fixture
def throttle_cache_key():
    """Build DRF's throttle cache key for ``scope``/``ident`` under the current test's prefix."""

    def make_key(scope, ident):
        return SimpleRateThrottle.cache_format % {"scope": scope, "ident": ident}

    return make_key


@pytest.fixture
def test_password():
    return "strong-test-pass"


@pytest.fixture
def test_email():
    return "foo@bar.com"


@pytest.fixture
def create_user(db, test_password, test_email):
    def make_user(**kwargs):
        kwargs["password"] = test_password
        kwargs["email"] = test_email
        if "username" not in kwargs:
            kwargs["username"] = str(uuid.uuid4())
        return CustomUser.objects.create_user(**kwargs)

    return make_user


@pytest.fixture
def create_editor_group(db):
    group, _ = Group.objects.get_or_create(name="editor")
    models = [
        Arc,
        Character,
        Creator,
        Credits,
        Imprint,
        Issue,
        Publisher,
        Series,
        Team,
        Universe,
    ]
    for model in models:
        ct = ContentType.objects.get_for_model(model)
        perms = Permission.objects.filter(content_type=ct)
        for perm in perms:
            if "add" in perm.codename:
                group.permissions.add(perm)
            if "change" in perm.codename:
                group.permissions.add(perm)
    return group


@pytest.fixture
def create_staff_user(create_user, create_editor_group):
    user: CustomUser = create_user()
    user.is_staff = True
    user.groups.add(create_editor_group)
    user.save()
    return user


@pytest.fixture
def auto_login_user(db, client, create_user, test_password):
    def make_auto_login(user=None):
        if user is None:
            user = create_user()
        client.login(username=user.username, password=test_password)
        return client, user

    return make_auto_login


@pytest.fixture
def api_client():
    from rest_framework.test import APIClient

    return APIClient()


@pytest.fixture
def api_client_with_credentials(db, create_user, api_client):
    user = create_user()
    api_client.force_authenticate(user=user)
    yield api_client
    api_client.force_authenticate(user=None)


@pytest.fixture
def api_client_with_staff_credentials(db, create_staff_user, api_client):
    api_client.force_authenticate(user=create_staff_user)
    yield api_client
    api_client.force_authenticate(user=None)


@pytest.fixture
def api_client_with_token_credentials(db, create_user, api_client):
    """Authenticates via a real Authorization header, unlike force_authenticate()
    (which bypasses DEFAULT_AUTHENTICATION_CLASSES entirely).
    """
    from users.models import ApiToken

    user = create_user()
    _instance, token = ApiToken.objects.create(user=user, name="test token")
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    yield api_client, user
    api_client.credentials()


@pytest.fixture(scope="session")
def django_db_setup(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        from django.db import connection

        call_command("loaddata", "../../comicsdb/fixtures/series_type.yaml")
        # Create system user with id=1 if it doesn't exist
        if not CustomUser.objects.filter(id=1).exists():
            user = CustomUser(
                id=1,
                username="system",
                email="system@metron.com",
                is_active=True,
            )
            user.set_password("system")
            user.save()

            # Reset the sequence to start from 2 so other users don't conflict
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT setval(pg_get_serial_sequence('users_customuser', 'id'), 2, false);"
                )


@pytest.fixture
def single_issue_type(db):
    return SeriesType.objects.get(name__icontains="single")


@pytest.fixture
def trade_paperback_type(db):
    return SeriesType.objects.get(name="Trade Paperback")


@pytest.fixture
def omnibus_type(db):
    return SeriesType.objects.get(name="Omnibus")


@pytest.fixture
def hardcover_type(db):
    return SeriesType.objects.get(name="Hardcover")

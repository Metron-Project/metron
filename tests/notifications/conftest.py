"""Fixtures for the notifications app: a kind of its own, so its tests need no source."""

import pytest
from django.db.models import Q
from django.test import Client

from notifications import registry

PING = "test.ping"
HIDDEN = "test.hidden"


class PingKind(registry.NotificationKind):
    def message(self, notification):
        return f"Ping from {notification.actor or 'nobody'}."

    def url(self, notification):
        return "/ping/"


class HiddenKind(PingKind):
    """Shows none of its notifications."""

    def visibility(self, user):
        return Q(pk__in=[])


@pytest.fixture(autouse=True)
def kinds(monkeypatch):
    """Register the test kinds, in a copy of the registry each test gets to itself."""
    monkeypatch.setattr(registry, "_kinds", dict(registry._kinds))
    registry.register(PingKind(PING, "Ping"), HiddenKind(HIDDEN, "Hidden"))


@pytest.fixture
def client_for():
    def make(user):
        client = Client()
        client.force_login(user)
        return client

    return make

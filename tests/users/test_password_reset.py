"""Tests for requesting a password reset."""

import pytest
from django.core import mail
from django.urls import reverse

from users.models import CustomUser

pytestmark = pytest.mark.django_db


def _request_reset(client, email):
    resp = client.post(reverse("password_reset"), {"email": email})
    assert resp.url == reverse("password_reset_done")
    return [message.to for message in mail.outbox]


@pytest.mark.parametrize(
    ("stored", "entered"),
    [
        ("jane.doe+metron@gmail.com", "janedoe@gmail.com"),
        ("janedoe@gmail.com", "jane.doe@googlemail.com"),
        ("janedoe@example.org", "JaneDoe@example.org"),
    ],
)
def test_reset_goes_to_stored_address(client, test_password, stored, entered):
    CustomUser.objects.create_user(username="jane", email=stored, password=test_password)
    assert _request_reset(client, entered) == [[stored]]


@pytest.mark.parametrize("entered", ["jane.doe@example.org", "someone@gmail.com"])
def test_no_reset_for_other_inboxes(client, test_password, entered):
    CustomUser.objects.create_user(
        username="jane", email="janedoe@example.org", password=test_password
    )
    assert _request_reset(client, entered) == []


@pytest.mark.parametrize("kwargs", [{"password": "pw", "is_active": False}, {"password": None}])
def test_no_reset_for_inactive_or_passwordless_users(client, kwargs):
    CustomUser.objects.create_user(username="jane", email="janedoe@gmail.com", **kwargs)
    assert _request_reset(client, "jane.doe@gmail.com") == []

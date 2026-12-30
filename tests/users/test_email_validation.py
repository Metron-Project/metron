"""Tests for users.forms.validate_email_allowed, shared by signup and email changes."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from users.forms import validate_email_allowed
from users.models import CustomUser

CHECK = "users.forms.check_email_domain"
CLEAN = {
    "disposable": False,
    "spam": False,
    "relay_domain": False,
    "mx": True,
    "suggested_domain": None,
}

pytestmark = pytest.mark.django_db


def _error(email, verdict=CLEAN):
    with patch(CHECK, return_value=verdict) as mock_check:
        try:
            validate_email_allowed(email)
        except ValidationError as exc:
            return exc.messages[0], mock_check
    return None, mock_check


@pytest.mark.parametrize(
    "email",
    [
        "x@mailinator.com",  # disposable-email-domains package
        "x@inbox.mailinator.com",  # subdomain of a package-listed domain
        "x@duck.com",  # hand-kept blocklist
        "x@Duck.COM",
    ],
)
def test_local_blocklists_reject_without_lookup(email):
    message, mock_check = _error(email)
    assert message == "Temporary email addresses are not allowed."
    mock_check.assert_not_called()


def test_allowlisted_domain_skips_lookup():
    message, mock_check = _error("x@Gmail.com")
    assert message is None
    mock_check.assert_not_called()


def test_clean_verdict_is_allowed():
    message, mock_check = _error("x@example.org")
    assert message is None
    mock_check.assert_called_once_with("x@example.org", "example.org")


def test_lookup_gets_normalized_domain():
    message, mock_check = _error("x@Example.ORG")
    assert message is None
    mock_check.assert_called_once_with("x@Example.ORG", "example.org")


def test_fails_open_without_verdict():
    message, _mock = _error("x@example.org", verdict=None)
    assert message is None


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"disposable": True}, "Temporary email addresses are not allowed."),
        ({"spam": True}, "Temporary email addresses are not allowed."),
        ({"relay_domain": True}, "Email forwarding addresses are not allowed."),
        ({"mx": False}, "Email address is not valid."),
        ({"mx": False, "suggested_domain": "gmail.com"}, "Did you mean x@gmail.com?"),
        # An unknown MX result isn't grounds to reject.
        ({"mx": None}, None),
        # A suggestion alone doesn't block an address that can receive mail.
        ({"suggested_domain": "gmail.com"}, None),
    ],
)
def test_verdict_mapping(overrides, expected):
    message, _mock = _error("x@example.org", verdict={**CLEAN, **overrides})
    assert message == expected


def test_malformed_address_is_rejected():
    message, _mock = _error("x@example.org", verdict={"invalid": True})
    assert message == "Email address is not valid."


def test_rate_limited_lookup_asks_user_to_retry():
    message, _mock = _error("x@example.org", verdict={"rate_limited": True})
    assert message == (
        "We couldn't verify your email address right now. Please try again in a moment."
    )


def test_address_without_domain_is_rejected():
    message, mock_check = _error("no-at-sign")
    assert message == "Email address is not valid."
    mock_check.assert_not_called()


@pytest.mark.parametrize(
    ("existing", "email"),
    [
        ("janedoe@gmail.com", "j.ane.doe@gmail.com"),
        ("j.a.n.e.doe@gmail.com", "janedoe+abc123@gmail.com"),
        ("jane.doe+one@gmail.com", "janedoe+two@gmail.com"),
        ("jane.doe+one@gmail.com", "JaneDoe@Gmail.com"),
        ("janedoe@googlemail.com", "jane.doe@gmail.com"),
        ("janedoe@example.org", "JaneDoe@Example.org"),
        # Quoting the local part doesn't change the mailbox.
        ("janedoe@gmail.com", '"janedoe"@gmail.com'),
        ("janedoe@gmail.com", '"jane.doe+tag"@gmail.com'),
        ("janedoe@gmail.com", r'"jane\doe"@gmail.com'),
        ('"jane.doe+tag"@gmail.com', "janedoe@gmail.com"),
        (r'"jane\doe"@gmail.com', "janedoe@gmail.com"),
    ],
)
@pytest.mark.parametrize("is_active", [True, False])
def test_same_inbox_is_rejected(existing, email, is_active):
    CustomUser.objects.create_user(username="jane", email=existing, is_active=is_active)
    message, mock_check = _error(email)
    assert message == "Email already exists"
    mock_check.assert_not_called()


@pytest.mark.parametrize(
    ("existing", "email"),
    [
        ("janedoe@gmail.com", "janedoe2@gmail.com"),
        ("janedoe@gmail.com", "xjanedoe@gmail.com"),
        ("janedoe@gmail.com", "janedoe@example.org"),
        # Regex characters in an address are taken literally.
        ("janedoe@gmail.com", "jane*doe@gmail.com"),
        # Other providers may treat dots and tags as distinct mailboxes.
        ("janedoe@example.org", "jane.doe@example.org"),
        ("janedoe@example.org", "janedoe+tag@example.org"),
    ],
)
def test_different_inbox_is_allowed(existing, email):
    CustomUser.objects.create_user(username="jane", email=existing)
    message, _mock = _error(email)
    assert message is None


def test_user_can_switch_to_alias_of_own_address():
    user = CustomUser.objects.create_user(username="jane", email="janedoe@gmail.com")
    validate_email_allowed("jane.doe+metron@gmail.com", exclude_pk=user.pk)


def _old_signup(**kwargs):
    return CustomUser.objects.create_user(
        username="jane",
        email="janedoe@gmail.com",
        **{
            "is_active": False,
            "email_confirmed": False,
            "date_joined": timezone.now() - timedelta(days=30),
            **kwargs,
        },
    )


@pytest.mark.parametrize("email", ["janedoe@gmail.com", "jane.doe@gmail.com"])
def test_expired_unactivated_signup_does_not_block(email):
    _old_signup()
    message, _mock = _error(email)
    assert message is None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"date_joined": timezone.now()},  # Activation link still valid.
        {"email_confirmed": True},  # Activated, then suspended.
        {"last_login": timezone.now()},  # Suspended; predates email_confirmed.
        {"is_active": True},
    ],
)
def test_other_accounts_still_block(kwargs):
    _old_signup(**kwargs)
    message, _mock = _error("jane.doe@gmail.com")
    assert message == "Email already exists"

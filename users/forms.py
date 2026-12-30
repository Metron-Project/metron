import logging
from typing import Any

from disposable_email_domains import blocklist as DISPOSABLE_DOMAINS  # noqa: N812
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.forms import (
    AuthenticationForm,
    PasswordResetForm,
    UserChangeForm,
    UserCreationForm,
)
from django.core.exceptions import ValidationError
from django.forms import (
    CharField,
    EmailField,
    EmailInput,
    Form,
    PasswordInput,
)
from django.utils.translation import gettext_lazy as _

from comicsdb.forms.widgets import ImageUploadWidget
from users import login_throttle
from users.models import CustomUser
from users.utils import check_email_domain

LOGGER = logging.getLogger(__name__)

# Providers that hand out temporary email addresses, on top of the
# disposable-email-domains package's list.
EMAIL_DOMAIN_BLOCKLIST = {
    "cloudinbox.top",
    "duck.com",
    "hey.com",
    "inboxes.app",
    "passinbox.com",
    "passmail.net",
    "officialwizard.xyz",
    "simplelogin.com",
    "sixtimesnine.org",
    "usemx.de",
}
# Well-known providers that skip the (paid) domain-check API call.
EMAIL_DOMAIN_ALLOWLIST = {"gmail.com", "yahoo.com", "proton.me"}


def validate_email_allowed(
    email: str, exclude_pk: int | None = None, *, remote: bool = True
) -> None:
    """Raise ValidationError unless ``email`` may be used for an account.

    Shared by signup and email changes so a profile edit can't bypass the
    signup checks. ``exclude_pk`` skips the user changing their own address.
    With ``remote=False`` only the local checks run, and the caller must call
    validate_email_remotely() itself once it's ok to spend a (metered) lookup.
    """
    if CustomUser.objects.is_inbox_taken(email, exclude_pk=exclude_pk):
        LOGGER.warning("'%s' already exists", email)
        raise ValidationError(_("Email already exists"))

    _local, domain = _split_email(email)
    if _is_blocklisted(domain):
        LOGGER.warning("'%s' is a temporary email address.", email)
        raise ValidationError(_("Temporary email addresses are not allowed."))

    if remote:
        validate_email_remotely(email)


def validate_email_remotely(email: str) -> None:
    """Raise ValidationError if UserCheck says ``email`` can't be used for an account."""
    local, domain = _split_email(email)
    if domain in EMAIL_DOMAIN_ALLOWLIST:
        return

    verdict = check_email_domain(email, domain)
    if verdict is None:
        # Fail open: the address already passed the local blocklists, and
        # check_email_domain has alerted us that the remote check is down.
        LOGGER.warning("Allowing '%s' without a UserCheck verdict", email)
        return
    if verdict.get("rate_limited"):
        LOGGER.warning("'%s' couldn't be checked: UserCheck is rate-limiting lookups", email)
        raise ValidationError(
            _("We couldn't verify your email address right now. Please try again in a moment.")
        )
    if verdict.get("invalid"):
        LOGGER.warning("'%s' is not a valid email address.", email)
        raise ValidationError(_("Email address is not valid."))
    if verdict["disposable"] or verdict["spam"]:
        LOGGER.warning("'%s' is a temporary or spam email address.", email)
        raise ValidationError(_("Temporary email addresses are not allowed."))
    if verdict["relay_domain"]:
        LOGGER.warning("'%s' is an email forwarding address.", email)
        raise ValidationError(_("Email forwarding addresses are not allowed."))
    if verdict["mx"] is False:
        LOGGER.warning("'%s' can't receive mail.", email)
        if suggested := verdict["suggested_domain"]:
            raise ValidationError(
                _("Did you mean %(suggestion)s?"), params={"suggestion": f"{local}@{suggested}"}
            )
        raise ValidationError(_("Email address is not valid."))


def _split_email(email: str) -> tuple[str, str]:
    """Split ``email`` into its local part and lowercased domain."""
    # Split on the last "@": a quoted local part may itself legally contain one.
    local, sep, domain = email.rpartition("@")
    if not sep or not local or not domain:
        LOGGER.warning("'%s' has no local part or domain", email)
        raise ValidationError(_("Email address is not valid."))
    return local, domain.lower()


def _is_blocklisted(domain: str) -> bool:
    """Whether ``domain``, or any domain it's a subdomain of, is a known throwaway provider."""
    labels = domain.split(".")
    for i in range(len(labels) - 1):
        candidate = ".".join(labels[i:])
        if candidate in EMAIL_DOMAIN_BLOCKLIST or candidate in DISPOSABLE_DOMAINS:
            return True
    return False


class CustomUserCreationForm(UserCreationForm):
    email = EmailField(
        max_length=254,
        help_text=_(
            "Required. Enter a valid email address. Temporary email addresses are not allowed."
        ),
        required=True,
    )

    def clean(self) -> dict[str, Any]:
        email: str = self.cleaned_data.get("email")
        if email is None:
            LOGGER.error("User didn't add an email address")
            raise ValidationError(_("Email address is not valid."))

        validate_email_allowed(email)
        return super().clean()

    class Meta(UserCreationForm):
        model = CustomUser
        fields = ("username", "email")


class CustomUserChangeForm(UserChangeForm):
    email = EmailField(
        max_length=254,
        help_text=_("Required. Enter a valid email address."),
        required=True,
        widget=EmailInput(attrs={"class": "input"}),
        error_messages={"required": _("Please provide valid email.")},
    )

    current_password = CharField(
        label=_("Current password"),
        required=False,
        strip=False,
        widget=PasswordInput(attrs={"autocomplete": "current-password", "class": "input"}),
        help_text=_("Required to change your email address."),
    )

    class Meta:
        model = CustomUser
        fields = (
            "username",
            "first_name",
            "last_name",
            "email",
            "bio",
            "image",
            "notification_digest",
        )
        widgets = {
            "image": ImageUploadWidget(),
        }

    def __init__(self, *args, request=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Used to rate-limit current_password guesses (see users.login_throttle).
        self.request = request
        # Captured before validation, which writes the submitted email onto the instance.
        self.original_email = self.instance.email
        # Left out of a submission, the current choice is kept.
        self.fields["notification_digest"].required = False

    @property
    def pending_email(self) -> str | None:
        """The new email address awaiting confirmation, or None if it wasn't changed."""
        email = self.cleaned_data.get("email")
        return email if email and email != self.original_email else None

    def clean_notification_digest(self):
        return self.cleaned_data.get("notification_digest") or self.instance.notification_digest

    def clean_email(self):
        email = self.cleaned_data["email"]
        if email != self.original_email:
            # The UserCheck lookup waits for clean(), once the password checks out.
            validate_email_allowed(email, exclude_pk=self.instance.pk, remote=False)
        return email

    def clean(self):
        cleaned_data = super().clean()
        if self.pending_email:
            password = cleaned_data.get("current_password")
            # clean() runs before the submitted fields are copied onto the instance,
            # so this still checks (and rate-limits) the stored username's password.
            result = (
                login_throttle.check_password(self.request, self.instance, password)
                if password
                else False
            )
            if result is None:
                self.add_error("current_password", login_throttle.LOCKED_MESSAGE)
            elif not result:
                self.add_error(
                    "current_password",
                    _("Enter your current password to change your email address."),
                )
            else:
                # Only spend a (metered) UserCheck lookup on a confirmed password, so
                # a logged-in session alone can't be used to burn through credits.
                try:
                    validate_email_remotely(self.pending_email)
                except ValidationError as e:
                    self.add_error("email", e)
        return cleaned_data

    def save(self, commit=True):
        # A new email address only takes effect once confirmed from that inbox
        # (see users.views.confirm_email_change), so keep the current one for now.
        user = super().save(commit=False)
        user.email = self.original_email
        if commit:
            user.save()
            self._save_m2m()
        return user


class AdminUserChangeForm(UserChangeForm):
    """User form for the admin, where staff edit other users' accounts directly.

    Unlike CustomUserChangeForm (a user editing their own profile), it doesn't ask
    for the account's password or defer email changes to a confirmation link.
    """

    email = EmailField(max_length=254, required=True)

    class Meta(UserChangeForm.Meta):
        model = CustomUser


class DeleteAccountForm(Form):
    password = CharField(
        label=_("Current password"),
        strip=False,
        widget=PasswordInput(attrs={"autocomplete": "current-password", "class": "input"}),
    )

    def __init__(self, user, *args, request=None, **kwargs):
        self.user = user
        # Used to rate-limit password guesses (see users.login_throttle).
        self.request = request
        super().__init__(*args, **kwargs)

    def clean_password(self):
        password = self.cleaned_data["password"]
        result = login_throttle.check_password(self.request, self.user, password)
        if result is None:
            raise ValidationError(login_throttle.LOCKED_MESSAGE)
        if not result:
            raise ValidationError(_("Your password was entered incorrectly."))
        return password


class InboxPasswordResetForm(PasswordResetForm):
    """Find accounts by inbox, like signup does, so any alias of the address works.

    Signup rejects an alias of a registered address without saying which one is
    registered. The email always goes to the address stored on the account.
    """

    def get_users(self, email):
        users = CustomUser.objects.with_same_inbox(email).filter(is_active=True)
        return (user for user in users if user.has_usable_password())


class ThrottledLoginFormMixin:
    """Report a rate-limited login as such, rather than as a wrong password.

    RateLimitedModelBackend marks the request when it refuses a login, and
    AuthenticationForm.clean() then raises its generic invalid-login error.
    """

    def clean(self):
        try:
            return super().clean()
        except ValidationError:
            if getattr(self.request, login_throttle.LOCKED_REQUEST_ATTR, False):
                raise ValidationError(login_throttle.LOCKED_MESSAGE, code="throttled") from None
            raise


class LoginForm(ThrottledLoginFormMixin, AuthenticationForm):
    pass


class AdminLoginForm(ThrottledLoginFormMixin, AdminAuthenticationForm):
    pass

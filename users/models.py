import re
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.base_user import BaseUserManager
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from knox.models import AbstractAuthToken
from sorl.thumbnail import ImageField

# (min_cents, slug, display_name, daily_limit), ordered by descending threshold so
# tier_for_amount can return on the first match ("round down to the nearest
# qualifying tier"). Mega Sponsor is a flat ceiling at $25+, not a per-dollar formula.
SUPPORTER_TIERS: tuple[tuple[int, str, str, int], ...] = (
    (2500, "mega_sponsor", _("Mega Sponsor"), 25000),
    (1000, "sponsor", _("Sponsor"), 15000),
    (500, "backer", _("Backer"), 10000),
    (200, "friend", _("Friend"), 7500),
)

_SUPPORTER_TIERS_BY_SLUG = {slug: (name, limit) for _, slug, name, limit in SUPPORTER_TIERS}


def tier_for_amount(cents: int) -> str | None:
    """Slug of the highest tier the amount qualifies for, or None if below Friend's minimum."""
    for min_cents, slug, _name, _limit in SUPPORTER_TIERS:
        if cents >= min_cents:
            return slug
    return None


# Both names deliver to the same inbox, whatever dots or "+tag" the local part has.
GMAIL_DOMAINS = frozenset({"gmail.com", "googlemail.com"})


class CustomUserManager(BaseUserManager):
    def with_same_inbox(self, email):
        """Users whose address reaches the same inbox as ``email``.

        Compares case-insensitively. For Gmail it also ignores dots, any "+tag" and
        quoting in the local part, and gmail.com versus googlemail.com.
        """
        local, _sep, domain = email.rpartition("@")
        base = re.sub(r'[."\\]', "", local.partition("+")[0])
        if domain.lower() not in GMAIL_DOMAINS or not base:
            return self.filter(email__iexact=email)
        # Stored addresses are kept as entered, so allow for all of that in the pattern.
        ignored = r'[."\\]*'
        local_pattern = ignored.join(re.escape(char) for char in base)
        domain_pattern = "|".join(re.escape(name) for name in sorted(GMAIL_DOMAINS))
        return self.filter(
            email__iregex=rf"^{ignored}{local_pattern}{ignored}(\+.*)?@({domain_pattern})$"
        )

    def is_inbox_taken(self, email, exclude_pk=None):
        """Whether another account already uses the inbox ``email`` delivers to.

        Signups that were never activated stop counting once their activation link has
        expired: the link can't be resent, so they'd block the inbox's owner for good.
        """
        # The link's token is made just after date_joined, so allow some slack to be
        # sure it's no longer valid.
        expired = timezone.now() - timedelta(seconds=settings.PASSWORD_RESET_TIMEOUT, hours=1)
        others = self.with_same_inbox(email).exclude(
            is_active=False,
            email_confirmed=False,
            last_login__isnull=True,
            date_joined__lt=expired,
        )
        if exclude_pk is not None:
            others = others.exclude(pk=exclude_pk)
        return others.exists()

    def _create_user(self, username, email, password=None, **extra_fields):
        if not username:
            raise ValueError("Users must have a username.")
        if not email:
            raise ValueError("Users must have an email address.")
        email = self.normalize_email(email)
        user = self.model(username=username, email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, username, email, password=None, **extra_fields):
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(username, email, password, **extra_fields)

    def create_superuser(self, username, email, password, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)

        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser must have is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True.")

        return self._create_user(username, email, password, **extra_fields)


class NotificationDigest(models.TextChoices):
    """How often to email a user their unread notifications."""

    OFF = "off", _("Never")
    DAILY = "daily", _("Daily")
    WEEKLY = "weekly", _("Weekly")


class CustomUser(AbstractUser):
    email_confirmed = models.BooleanField(db_default=False)
    bio = models.TextField(blank=True)
    image = ImageField(upload_to="user/", blank=True)
    supporter_until = models.DateTimeField(blank=True, null=True)
    supporter_tier = models.CharField(
        max_length=20,
        blank=True,
        choices=[(slug, name) for _, slug, name, _ in reversed(SUPPORTER_TIERS)],
    )

    #: Email digests of notifications (``notifications`` ``send_notification_digests``).
    notification_digest = models.CharField(
        _("Notification emails"),
        max_length=6,
        choices=NotificationDigest,
        default=NotificationDigest.OFF,
        help_text=_("Get an email listing your unread notifications."),
    )
    #: When the last digest was sent.
    notification_digest_sent_at = models.DateTimeField(null=True, blank=True)

    objects = CustomUserManager()

    def __str__(self):
        return self.username

    @property
    def is_supporter(self):
        if self.is_superuser:
            return True
        return bool(self.supporter_until and self.supporter_until > timezone.now())

    @property
    def _effective_tier(self) -> tuple[str, int] | None:
        """(display_name, daily_limit) for the active tier, or None."""
        if not self.is_supporter:
            return None
        if self.is_superuser:
            return _SUPPORTER_TIERS_BY_SLUG["mega_sponsor"]
        tier = _SUPPORTER_TIERS_BY_SLUG.get(self.supporter_tier)
        # Defensive fallback: is_supporter True but supporter_tier blank/unrecognized
        # shouldn't normally happen (the sync command always sets both together), but
        # fail open to the lowest tier (Friend) rather than silently granting nothing.
        return tier or _SUPPORTER_TIERS_BY_SLUG[SUPPORTER_TIERS[-1][1]]

    @property
    def supporter_daily_limit(self) -> int | None:
        tier = self._effective_tier
        return tier[1] if tier else None

    @property
    def supporter_tier_display(self) -> str | None:
        tier = self._effective_tier
        return tier[0] if tier else None


class SignupSettings(models.Model):
    """Singleton toggle controlling whether new account signups are open."""

    signups_enabled = models.BooleanField(default=True)
    disabled_message = models.CharField(
        max_length=255,
        blank=True,
        default=_("New account signups are temporarily disabled. Please check back later."),
    )

    class Meta:
        verbose_name = _("Signup settings")
        verbose_name_plural = _("Signup settings")

    def __str__(self):
        return "Signup settings"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class ApiToken(AbstractAuthToken):
    """Knox auth token, swapped in via KNOX_TOKEN_MODEL to add a user-facing name.

    Lets a user tell apart e.g. "Mokkari script" from "phone app" in their token
    list, since stock knox.AuthToken has no label field of its own.
    """

    name = models.CharField(max_length=64, blank=True)

    def __str__(self) -> str:
        return self.name or f"Token created {self.created:%Y-%m-%d}"


class OpenCollectiveDonation(models.Model):
    """A single processed OpenCollective contribution, used as an idempotency/audit record."""

    transaction_id = models.CharField(max_length=64, unique=True)
    user = models.ForeignKey(
        CustomUser,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="opencollective_donations",
    )
    email = models.EmailField()
    amount = models.IntegerField(help_text=_("Donation amount in cents."))
    donated_at = models.DateTimeField()
    frequency = models.CharField(
        max_length=10,
        blank=True,
        choices=[
            ("monthly", _("Monthly")),
            ("yearly", _("Yearly")),
            ("onetime", _("One-time")),
        ],
        help_text=_("The underlying OpenCollective order's frequency."),
    )
    created_on = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.email} - {self.transaction_id}"

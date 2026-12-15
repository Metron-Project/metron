from decimal import Decimal

from django.db import models
from django.db.models.functions import Now
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from djmoney.models.fields import MoneyField

from comicsdb.models.issue import Issue
from users.models import CustomUser

# CGC Grading Scale choices
GRADE_CHOICES = [
    (Decimal("10.0"), _("10.0 (Gem Mint)")),
    (Decimal("9.9"), _("9.9 (Mint)")),
    (Decimal("9.8"), _("9.8 (NM/M - Near Mint/Mint)")),
    (Decimal("9.6"), _("9.6 (NM+ - Near Mint+)")),
    (Decimal("9.4"), _("9.4 (NM - Near Mint)")),
    (Decimal("9.2"), _("9.2 (NM- - Near Mint-)")),
    (Decimal("9.0"), _("9.0 (VF/NM - Very Fine/Near Mint)")),
    (Decimal("8.5"), _("8.5 (VF+ - Very Fine+)")),
    (Decimal("8.0"), _("8.0 (VF - Very Fine)")),
    (Decimal("7.5"), _("7.5 (VF- - Very Fine-)")),
    (Decimal("7.0"), _("7.0 (FN/VF - Fine/Very Fine)")),
    (Decimal("6.5"), _("6.5 (FN+ - Fine+)")),
    (Decimal("6.0"), _("6.0 (FN - Fine)")),
    (Decimal("5.5"), _("5.5 (FN- - Fine-)")),
    (Decimal("5.0"), _("5.0 (VG/FN - Very Good/Fine)")),
    (Decimal("4.5"), _("4.5 (VG+ - Very Good+)")),
    (Decimal("4.0"), _("4.0 (VG - Very Good)")),
    (Decimal("3.5"), _("3.5 (VG- - Very Good-)")),
    (Decimal("3.0"), _("3.0 (GD/VG - Good/Very Good)")),
    (Decimal("2.5"), _("2.5 (GD+ - Good+)")),
    (Decimal("2.0"), _("2.0 (GD - Good)")),
    (Decimal("1.8"), _("1.8 (GD- - Good-)")),
    (Decimal("1.5"), _("1.5 (FR/GD - Fair/Good)")),
    (Decimal("1.0"), _("1.0 (FR - Fair)")),
    (Decimal("0.5"), _("0.5 (PR - Poor)")),
]


class CollectionItem(models.Model):
    """Model for tracking a user's comic book collection."""

    class BookFormat(models.TextChoices):
        PRINT = "PRINT", _("Print")
        DIGITAL = "DIGITAL", _("Digital")
        BOTH = "BOTH", _("Both")

    class GradingCompany(models.TextChoices):
        CGC = "CGC", _("CGC (Certified Guaranty Company)")
        CBCS = "CBCS", _("CBCS (Comic Book Certification Service)")
        PGX = "PGX", _("PGX (Professional Grading Experts)")

    # Relationships
    user = models.ForeignKey(
        CustomUser,
        on_delete=models.CASCADE,
        related_name="collection_items",
        # Covered by the (user, issue) unique constraint, which leads with user.
        db_index=False,
        help_text=_("The user who owns this collection item"),
    )
    issue = models.ForeignKey(
        Issue,
        on_delete=models.CASCADE,
        related_name="in_collections",
        help_text=_("The issue in this collection"),
    )

    # Collection metadata
    quantity = models.PositiveSmallIntegerField(default=1, help_text=_("Number of copies owned"))
    book_format = models.CharField(
        max_length=10,
        choices=BookFormat.choices,
        default=BookFormat.PRINT,
        help_text=_("Format of the comic (print, digital, or both)"),
    )

    # Grading information
    grade = models.DecimalField(
        max_digits=3,
        decimal_places=1,
        null=True,
        blank=True,
        choices=GRADE_CHOICES,
        help_text=_("Comic book grade (CGC scale)"),
    )
    grading_company = models.CharField(
        max_length=10,
        choices=GradingCompany.choices,
        blank=True,
        default="",
        help_text=_("Professional grading company (leave blank for user-assessed grade)"),
    )

    # Purchase information
    purchase_date = models.DateField(
        null=True, blank=True, help_text=_("Date when the issue was purchased")
    )
    purchase_price = MoneyField(
        _("Purchase Price"),
        max_digits=7,
        decimal_places=2,
        blank=True,
        null=True,
        help_text=_("Price paid for this issue"),
    )
    purchase_store = models.CharField(
        max_length=255, blank=True, help_text=_("Store or vendor where purchased")
    )

    # Storage and notes
    storage_location = models.CharField(
        max_length=255, blank=True, help_text=_("Physical location where the issue is stored")
    )
    notes = models.TextField(blank=True, help_text=_("Additional notes about this collection item"))

    # Reading tracking
    is_read = models.BooleanField(default=False, help_text=_("Whether the issue has been read"))
    date_read = models.DateTimeField(
        null=True,
        blank=True,
        help_text=_("Date and time when the issue was last read (synced from read_dates)"),
    )
    rating = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        choices=[(i, i) for i in range(1, 6)],
        help_text=_("Star rating (1-5) for this issue"),
    )

    # Timestamps
    created_on = models.DateTimeField(db_default=Now())
    modified = models.DateTimeField(auto_now=True)

    class Meta:
        # No default ordering: it would join issue and series into every query
        # that doesn't order itself. Views that list items set their own order.
        constraints = [
            models.UniqueConstraint(fields=["user", "issue"], name="unique_collection_user_issue"),
        ]
        indexes = [
            models.Index(fields=["user", "purchase_date"], name="user_purchase_date_idx"),
            models.Index(fields=["user", "book_format"], name="user_format_idx"),
            models.Index(fields=["user", "is_read"], name="user_is_read_idx"),
            models.Index(fields=["user", "grade"], name="user_grade_idx"),
            models.Index(fields=["user", "grading_company"], name="user_grading_company_idx"),
        ]
        verbose_name = _("Collection Item")
        verbose_name_plural = _("Collection Items")

    def __str__(self) -> str:
        return f"{self.user.username}: {self.issue} (x{self.quantity})"

    def get_absolute_url(self):
        return reverse("user_collection:detail", args=[self.pk])

    def get_read_count(self):
        """Return the number of times this item has been read."""
        return self.read_dates.count()

    def get_latest_read_date(self):
        """Return the most recent read date, or None."""
        latest = self.read_dates.first()  # Already ordered by -read_date
        return latest.read_date if latest else None

    def sync_read_state(self):
        """Recompute ``date_read``/``is_read`` from this item's read dates and save them.

        ``date_read`` becomes the latest read date, and ``is_read`` whether there is one.
        Call it after read dates are added or removed by any route other than
        ``add_read_date``/``remove_read_date`` (e.g. the admin).
        """
        self.date_read = self.get_latest_read_date()
        self.is_read = self.date_read is not None
        # ``modified`` must be listed: auto_now is skipped when update_fields omits it.
        self.save(update_fields=["is_read", "date_read", "modified"])

    def add_read_date(self, read_date=None):
        """Record a read (now, unless ``read_date`` is given) and resync the read state.

        ``date_read`` stays the latest read, so a backdated entry doesn't replace it.
        """
        ReadDate.objects.create(collection_item=self, read_date=read_date or timezone.now())
        self.sync_read_state()

    def remove_read_date(self, read_date):
        """Delete ``read_date`` and resync the read state from the reads left."""
        read_date.delete()
        self.sync_read_state()


class ReadDate(models.Model):
    """Track individual read dates for collection items."""

    collection_item = models.ForeignKey(
        CollectionItem,
        on_delete=models.CASCADE,
        related_name="read_dates",
        # Covered by collection_read_date_idx, which leads with collection_item.
        db_index=False,
        help_text=_("The collection item this read date belongs to"),
    )
    read_date = models.DateTimeField(help_text=_("Date and time when the issue was read"))
    created_on = models.DateTimeField(db_default=Now())

    class Meta:
        ordering = ["-read_date"]
        indexes = [
            models.Index(fields=["collection_item", "-read_date"], name="collection_read_date_idx"),
        ]
        verbose_name = _("Read Date")
        verbose_name_plural = _("Read Dates")

    def __str__(self) -> str:
        return f"{self.collection_item} - {self.read_date}"

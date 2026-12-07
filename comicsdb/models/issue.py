import contextlib
import itertools
import logging
from datetime import date

import imagehash
from django.contrib.contenttypes.fields import GenericRelation
from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import models
from django.db.models.functions import Upper
from django.db.models.signals import pre_save
from django.urls import reverse
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _
from djmoney.models.fields import MoneyField
from PIL import Image
from sorl.thumbnail import ImageField

from comicsdb.files import avoid_overwrite, delete_file_on_commit
from comicsdb.models.arc import Arc
from comicsdb.models.attribution import Attribution
from comicsdb.models.character import Character
from comicsdb.models.common import CommonInfo
from comicsdb.models.creator import Creator
from comicsdb.models.history import SymmetricalHistoricalRecords
from comicsdb.models.rating import Rating
from comicsdb.models.series import Series, SeriesType
from comicsdb.models.team import Team
from comicsdb.models.universe import Universe
from comicsdb.validators import clean_upc, validate_upc_format
from users.models import CustomUser

LOGGER = logging.getLogger(__name__)


class GraphicNovelManager(models.Manager):
    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .filter(series__series_type_id=SeriesType.GRAPHIC_NOVEL)
            .select_related("series", "series__series_type")
        )


class TradePaperbackManager(models.Manager):
    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .filter(series__series_type_id=SeriesType.TRADE_PAPERBACK)
            .select_related("series", "series__series_type")
        )


#: A perceptual hash (ImageHash phash) as stored in Issue.cover_hash: 16 hex digits (64 bits).
PHASH_REGEX = r"^[0-9a-fA-F]{16}$"


class HexToBigint(models.Func):
    """Reinterpret a 16-character hex string as a signed 64-bit integer (PostgreSQL)."""

    template = "('x' || %(expressions)s)::bit(64)::bigint"
    output_field = models.BigIntegerField()


class Issue(CommonInfo):
    series = models.ForeignKey(Series, on_delete=models.CASCADE, related_name="issues")
    name = ArrayField(models.CharField(_("Story Title"), max_length=150), blank=True, default=list)
    title = models.CharField(_("Collection Title"), max_length=255, blank=True)
    number = models.CharField(max_length=25)
    alt_number = models.CharField(_("Alternative Number"), max_length=25, blank=True)
    cover_date = models.DateField(_("Cover Date"))
    store_date = models.DateField(_("In Store Date"), null=True, blank=True)
    foc_date = models.DateField(_("Final Order Cutoff Date"), null=True, blank=True)
    price = MoneyField(_("Cover Price"), max_digits=8, decimal_places=2, blank=True, null=True)
    rating = models.ForeignKey(Rating, default=1, on_delete=models.SET_DEFAULT)
    sku = models.CharField(_("Distributor SKU"), max_length=12, blank=True)
    isbn = models.CharField(_("ISBN"), max_length=13, blank=True)
    upc = models.CharField(
        _("UPC Code"), max_length=20, blank=True, validators=[validate_upc_format]
    )
    page = models.PositiveSmallIntegerField(_("Page Count"), null=True, blank=True)
    image = ImageField(_("Cover"), upload_to="issue/%Y/%m/%d/", blank=True)
    cover_hash = models.CharField(_("Cover Hash"), max_length=16, blank=True)
    # cover_hash as a 64-bit integer for fast Hamming-distance search; NULL when the hash is
    # blank or malformed. Indexed (covering id) so near-match searches can scan the small index
    # instead of the issue table.
    cover_hash_bits = models.GeneratedField(
        expression=models.Case(
            models.When(cover_hash__regex=PHASH_REGEX, then=HexToBigint("cover_hash")),
            default=None,
        ),
        output_field=models.BigIntegerField(null=True),
        db_persist=True,
    )
    desc_is_solicitation = models.BooleanField(
        _("Description is a solicitation"),
        default=False,
        help_text=_("The description is the publisher's solicitation text."),
    )
    arcs = models.ManyToManyField(Arc, blank=True, related_name="issues")
    creators = models.ManyToManyField(Creator, through="Credits", blank=True, related_name="issues")
    characters = models.ManyToManyField(Character, blank=True, related_name="issues")
    teams = models.ManyToManyField(Team, blank=True, related_name="issues")
    universes = models.ManyToManyField(Universe, blank=True, related_name="issues")
    reprints = models.ManyToManyField("self", blank=True)
    attribution = GenericRelation(Attribution, related_query_name="issues")
    created_by = models.ForeignKey(
        CustomUser, default=1, on_delete=models.SET_DEFAULT, related_name="issues_created"
    )
    edited_by = models.ForeignKey(
        CustomUser, default=1, on_delete=models.SET_DEFAULT, related_name="issues_edited"
    )
    history = SymmetricalHistoricalRecords(
        m2m_fields=[arcs, characters, teams, universes, reprints],
        excluded_fields=["cover_hash_bits"],
    )

    objects = models.Manager()
    graphic_novels = GraphicNovelManager()
    tpb = TradePaperbackManager()

    def get_absolute_url(self):
        return reverse("issue:detail", args=[self.slug])

    @property
    def wikipedia(self):
        return self.attribution.filter(source=Attribution.Source.WIKIPEDIA)

    @property
    def marvel(self):
        return self.attribution.filter(source=Attribution.Source.MARVEL)

    @property
    def is_foc_past_due(self) -> bool:
        return self.foc_date is not None and date.today() > self.foc_date

    @property
    def is_released(self) -> bool:
        return self.store_date is None or date.today() >= self.store_date

    def clean(self) -> None:
        super().clean()
        clean_upc(self.upc, self.cover_date)

    def clean_variant_upcs(self) -> None:
        """
        Validate the stored variants' UPCs against this issue's cover date.

        Not called from `clean()`: the site and admin validate variants in a formset against
        the edited issue, so a cover date change can be submitted together with the variant
        UPC fixes it needs. Callers that can't edit variants alongside the issue, like the API,
        call this when the cover date changes.

        Raises:
            ValidationError: Keyed on the `cover_date` field for each variant whose UPC is
                invalid for the cover date.
        """
        if self.pk is None:
            return
        errors = []
        for variant in self.variants.all():
            variant.issue = self
            try:
                variant.clean()
            except ValidationError as exc:
                errors.extend(
                    ValidationError(
                        _("Variant UPC %(upc)s: %(error)s"),
                        code=error.code,
                        params={"upc": variant.upc, "error": " ".join(error.messages)},
                    )
                    for error in exc.error_dict.get("upc", [])
                )
        if errors:
            raise ValidationError({"cover_date": errors})

    def save(self, *args, **kwargs) -> None:
        # Let's delete the original image if we're replacing it by uploading a new one.
        replaced = None
        with contextlib.suppress(ObjectDoesNotExist):
            this: Issue = Issue.objects.get(id=self.id)
            if this.image and this.image != self.image:
                if self.image:
                    LOGGER.info("Replacing '%s' with '%s'", this.image, self.image)
                else:
                    LOGGER.info("Replacing '%s' with 'None'.", this.image)
                replaced = this.image
        avoid_overwrite(self)
        super().save(*args, **kwargs)
        # Only once the row is written: outside a transaction the deletion runs at once,
        # and it skips a file still in use, as the old row's would be.
        if replaced:
            delete_file_on_commit(replaced, self)

    def __str__(self) -> str:
        match self.series.series_type_id:
            case SeriesType.DIGITAL_CHAPTERS:
                return f"{self.series} Chapter #{self.number}"
            case _:
                return f"{self.series} #{self.number}"

    class Meta:
        indexes = [
            models.Index(
                fields=["series", "cover_date", "store_date", "number"],
                name="series_cover_store_num_idx",
            ),
            models.Index(fields=["series", "number"], name="series_number_idx"),
            models.Index(
                "series",
                Upper("number"),
                name="issue_series_upper_num_idx",
            ),
            models.Index(fields=["store_date"], name="issue_store_date_idx"),
            models.Index(fields=["foc_date"], name="issue_foc_date_idx"),
            models.Index(fields=["cv_id"], name="issue_cv_id_idx"),
            models.Index(fields=["gcd_id"], name="issue_gcd_id_idx"),
            models.Index(
                fields=["cover_hash_bits"],
                include=["id"],
                condition=models.Q(cover_hash_bits__isnull=False),
                name="issue_cover_hash_bits_idx",
            ),
        ]
        ordering = ["series__sort_name", "cover_date", "store_date", "number", "id"]
        unique_together = ["series", "number"]


def desc_changed(old: str | None, new: str | None) -> bool:
    """Compare descriptions, ignoring line-ending and surrounding whitespace differences.

    Browsers submit textarea newlines as CRLF, while API clients usually send LF, so the same
    text can arrive in different forms.
    """

    def normalize(desc: str | None) -> str:
        return (desc or "").replace("\r\n", "\n").replace("\r", "\n").strip()

    return normalize(old) != normalize(new)


def generate_issue_slug(instance: Issue):
    base_slug = slugify(f"{instance.series.slug}-{instance.number}")

    # Fetch all matching slugs at once to avoid multiple database queries
    existing_slugs = set(
        Issue.objects.filter(slug__startswith=base_slug).values_list("slug", flat=True)
    )

    if base_slug not in existing_slugs:
        return base_slug

    for i in itertools.count(1):
        slug_candidate = f"{base_slug}-{i}"
        if slug_candidate not in existing_slugs:
            return slug_candidate

    # This should never be reached due to itertools.count() being infinite
    return base_slug  # pragma: no cover


def pre_save_issue_slug(sender, instance: Issue, *args, **kwargs) -> None:
    if not instance.slug:
        instance.slug = generate_issue_slug(instance)


def generate_cover_hash(instance: Issue) -> str:
    try:
        with Image.open(instance.image) as img:
            return str(imagehash.phash(img))
    except OSError as e:
        LOGGER.error("Unable to generate cover hash for '%s': %s", instance, e)
        return ""


def pre_save_cover_hash(sender, instance: Issue, *args, **kwargs) -> None:
    if instance.image:
        # Skip S3 download if the image field hasn't changed
        if instance.pk:
            try:
                old_image = Issue.objects.filter(pk=instance.pk).values_list("image", flat=True)[0]
                if old_image == instance.image.name and instance.cover_hash:
                    return
            except IndexError:
                pass
        ch = generate_cover_hash(instance)
        if instance.cover_hash != ch:
            LOGGER.info(
                "Updating cover hash from '%s' to '%s' for %s",
                instance.cover_hash,
                ch,
                instance,
            )
            instance.cover_hash = ch
        return

    if instance.cover_hash:
        LOGGER.info("Updating cover hash from '%s' to '' for %s", instance.cover_hash, instance)
        instance.cover_hash = ""
        return


def pre_save_desc_is_solicitation(sender, instance: Issue, *args, **kwargs) -> None:
    # There is no solicitation text without a description.
    if instance.desc_is_solicitation and not (instance.desc or "").strip():
        instance.desc_is_solicitation = False


pre_save.connect(pre_save_issue_slug, sender=Issue)
pre_save.connect(pre_save_cover_hash, sender=Issue)
pre_save.connect(pre_save_desc_is_solicitation, sender=Issue)

import itertools
from typing import TYPE_CHECKING

from django.conf import global_settings
from django.contrib.contenttypes.fields import GenericRelation
from django.contrib.postgres.fields import ArrayField
from django.contrib.postgres.indexes import GinIndex, OpClass
from django.contrib.postgres.lookups import Unaccent
from django.db import models
from django.db.models.functions import Upper
from django.db.models.signals import pre_save
from django.urls import reverse
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _

from comicsdb.db_functions import ArrayToString
from comicsdb.models.attribution import Attribution
from comicsdb.models.common import CommonInfo
from comicsdb.models.genre import Genre
from comicsdb.models.history import SymmetricalHistoricalRecords
from comicsdb.models.imprint import Imprint
from comicsdb.models.publisher import Publisher
from users.models import CustomUser

if TYPE_CHECKING:
    from sorl.thumbnail import ImageField


class SeriesType(models.Model):
    # Primary keys of the series type rows loaded from comicsdb/fixtures/series_type.yaml.
    ONE_SHOT = 5
    ANNUAL_SERIES = 6
    HARDCOVER = 8
    GRAPHIC_NOVEL = 9
    TRADE_PAPERBACK = 10
    LIMITED_SERIES = 11
    DIGITAL_CHAPTERS = 12
    SINGLE_ISSUE = 13
    OMNIBUS = 14

    name = models.CharField(max_length=255)
    notes = models.TextField(blank=True)
    modified = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Series(CommonInfo):
    class Status(models.IntegerChoices):
        CANCELLED = 1, _("Cancelled")
        COMPLETED = 2, _("Completed")
        HIATUS = 3, _("Hiatus")
        ONGOING = 4, _("Ongoing")

    sort_name = models.CharField(max_length=255)
    alt_names = ArrayField(
        models.CharField(max_length=255),
        blank=True,
        default=list,
        verbose_name=_("Alternative Names"),
    )
    language = models.CharField(
        _("Language"),
        max_length=10,
        choices=global_settings.LANGUAGES,
        default="en",
        blank=True,
    )
    volume = models.PositiveSmallIntegerField(_("Volume Number"))
    year_began = models.PositiveSmallIntegerField(_("Year Began"))
    year_end = models.PositiveSmallIntegerField(_("Year Ended"), null=True, blank=True)
    series_type = models.ForeignKey(SeriesType, on_delete=models.CASCADE)
    status = models.IntegerField(choices=Status.choices, default=Status.ONGOING)
    publisher = models.ForeignKey(Publisher, on_delete=models.CASCADE, related_name="series")
    imprint = models.ForeignKey(
        Imprint, on_delete=models.SET_NULL, null=True, blank=True, related_name="series"
    )
    collection = models.BooleanField(
        _("Allow Collection Title"),
        db_default=False,
        help_text=_(
            "Whether a series has a collection title. "
            "Normally this only applies to Trade Paperbacks."
        ),
    )
    genres = models.ManyToManyField(Genre, blank=True, related_name="series")
    associated = models.ManyToManyField("self", blank=True)
    attribution = GenericRelation(Attribution, related_query_name="series")
    created_by = models.ForeignKey(
        CustomUser, default=1, on_delete=models.SET_DEFAULT, related_name="series_created"
    )
    edited_by = models.ForeignKey(
        CustomUser, default=1, on_delete=models.SET_DEFAULT, related_name="series_edited"
    )
    history = SymmetricalHistoricalRecords(m2m_fields=[genres, associated])

    def get_absolute_url(self):
        return reverse("series:detail", args=[self.slug])

    def __str__(self) -> str:
        match self.series_type_id:
            case SeriesType.DIGITAL_CHAPTERS:
                return f"{self.name} ({self.year_began}) Digital"
            case SeriesType.TRADE_PAPERBACK:
                return f"{self.name} TPB ({self.year_began})"
            case SeriesType.HARDCOVER:
                return f"{self.name} HC ({self.year_began})"
            case SeriesType.GRAPHIC_NOVEL:
                return f"{self.name} GN ({self.year_began})"
            case _:
                return f"{self.name} ({self.year_began})"

    def first_issue_cover(self) -> ImageField | None:
        try:
            return self.issues.first().image
        except AttributeError:
            return None

    class Meta:
        indexes = [
            models.Index(fields=["sort_name", "year_began"], name="sort_year_began_idx"),
            GinIndex(
                OpClass(Upper(Unaccent("name")), name="gin_trgm_ops"),
                name="series_name_unaccent_trgm_idx",
            ),
            GinIndex(
                OpClass(Upper(ArrayToString("alt_names")), name="gin_trgm_ops"),
                name="series_alt_names_trgm_idx",
            ),
            models.Index(fields=["cv_id"], name="series_cv_id_idx"),
            models.Index(fields=["gcd_id"], name="series_gcd_id_idx"),
        ]
        ordering = ["sort_name", "year_began", "id"]
        unique_together = ["publisher", "name", "volume", "series_type"]
        verbose_name_plural = _("Series")


def generate_series_slug(instance):
    base_slug = slugify(f"{instance.name}-{instance.year_began}")
    klass = instance.__class__

    # Fetch all matching slugs at once to avoid multiple database queries
    existing_slugs = set(
        klass.objects.filter(slug__startswith=base_slug).values_list("slug", flat=True)
    )

    if base_slug not in existing_slugs:
        return base_slug

    for i in itertools.count(1):
        slug_candidate = f"{base_slug}-{i}"
        if slug_candidate not in existing_slugs:
            return slug_candidate

    # This should never be reached due to itertools.count() being infinite
    return base_slug  # pragma: no cover


def pre_save_series_slug(sender, instance, **kwargs):
    if not instance.slug:
        instance.slug = generate_series_slug(instance)


pre_save.connect(pre_save_series_slug, sender=Series, dispatch_uid="pre_save_series")

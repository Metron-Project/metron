import itertools

from django.db import models
from django.db.models.functions import Now
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _

from comicsdb.external_links import external_url

MIN_RATING = 1
MAX_RATING = 5
RATING_CHOICES = [(i, str(i)) for i in range(MIN_RATING, MAX_RATING + 1)]


def generate_slug_from_name(instance):
    base_slug = (
        slugify(f"{instance.name}-slug") if instance.name.isdigit() else slugify(instance.name)
    )
    klass = instance.__class__
    if not base_slug:
        # A name with no ASCII letters or digits (e.g. "!!!" or "日本語") slugifies
        # to "", which no <slug:slug> URL can reverse; fall back to the model name.
        base_slug = klass._meta.model_name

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


def pre_save_slug(sender, instance, **kwargs):
    if not instance.slug:
        instance.slug = generate_slug_from_name(instance)


class CommonInfo(models.Model):
    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True)
    desc = models.TextField(_("Description"), blank=True)
    cv_id = models.PositiveIntegerField(_("Comic Vine ID"), null=True, blank=True, unique=True)
    gcd_id = models.PositiveIntegerField(_("GCD ID"), null=True, blank=True, unique=True)
    modified = models.DateTimeField(auto_now=True)
    created_on = models.DateTimeField(db_default=Now())

    class Meta:
        abstract = True

    @property
    def cv_url(self):
        """The Comic Vine page ``cv_id`` names, or "" if there is none."""
        return external_url(type(self), "cv_id", self.cv_id)

    @property
    def gcd_url(self):
        """The GCD page ``gcd_id`` names, or "" if there is none."""
        return external_url(type(self), "gcd_id", self.gcd_id)


class AbstractRating(models.Model):
    """Abstract base for a user's 1-5 star rating of a related object."""

    rating = models.PositiveSmallIntegerField(
        choices=RATING_CHOICES,
        help_text=_("Star rating (1-5)"),
    )
    created_on = models.DateTimeField(db_default=Now())
    modified = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True

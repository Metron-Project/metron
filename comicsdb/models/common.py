import itertools
from functools import partial

from django.db import models, transaction
from django.db.models.functions import Now
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _

MIN_RATING = 1
MAX_RATING = 5
RATING_CHOICES = [(i, str(i)) for i in range(MIN_RATING, MAX_RATING + 1)]


def delete_file_on_commit(fieldfile):
    """Delete ``fieldfile``'s file once the current transaction commits.

    Deleted at once, a file outlives nothing: if the transaction then rolls back, the
    restored row points at a file that is gone. Outside a transaction it is deleted now.
    """
    transaction.on_commit(partial(fieldfile.delete, save=False))


def generate_slug_from_name(instance):
    base_slug = (
        slugify(f"{instance.name}-slug") if instance.name.isdigit() else slugify(instance.name)
    )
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

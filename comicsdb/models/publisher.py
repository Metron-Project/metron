import contextlib
import logging

from django.contrib.contenttypes.fields import GenericRelation
from django.contrib.postgres.fields import ArrayField
from django.contrib.postgres.indexes import GinIndex, OpClass
from django.contrib.postgres.lookups import Unaccent
from django.core.exceptions import ObjectDoesNotExist
from django.db import models
from django.db.models.functions import Upper
from django.db.models.signals import pre_save
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django_countries.fields import CountryField
from simple_history.models import HistoricalRecords
from sorl.thumbnail import ImageField

from comicsdb.db_functions import ArrayToString
from comicsdb.files import avoid_overwrite, delete_file_on_commit
from comicsdb.models.attribution import Attribution
from comicsdb.models.common import CommonInfo, pre_save_slug
from users.models import CustomUser

LOGGER = logging.getLogger(__name__)


class Publisher(CommonInfo):
    founded = models.PositiveSmallIntegerField("Year Founded", null=True, blank=True)
    alt_names = ArrayField(
        models.CharField(max_length=255),
        blank=True,
        default=list,
        verbose_name=_("Alternative Names"),
    )
    country = CountryField(default="US")
    image = ImageField("Logo", upload_to="publisher/%Y/%m/%d/", blank=True)
    attribution = GenericRelation(Attribution, related_query_name="publishers")
    created_by = models.ForeignKey(
        CustomUser, default=1, on_delete=models.SET_DEFAULT, related_name="publishers_created"
    )
    edited_by = models.ForeignKey(
        CustomUser, default=1, on_delete=models.SET_DEFAULT, related_name="publishers_edited"
    )
    history = HistoricalRecords()

    def save(self, *args, **kwargs) -> None:
        # Let's delete the original image if we're replacing it by uploading a new one.
        replaced = None
        with contextlib.suppress(ObjectDoesNotExist):
            this = Publisher.objects.get(id=self.id)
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

    def get_absolute_url(self):
        return reverse("publisher:detail", args=[self.slug])

    @property
    def wikipedia(self):
        return self.attribution.filter(source=Attribution.Source.WIKIPEDIA)

    @property
    def marvel(self):
        return self.attribution.filter(source=Attribution.Source.MARVEL)

    def __str__(self) -> str:
        return self.name

    class Meta:
        indexes = [
            GinIndex(
                OpClass(Upper(Unaccent("name")), name="gin_trgm_ops"),
                name="publisher_name_trgm_idx",
            ),
            GinIndex(
                OpClass(Upper(ArrayToString("alt_names")), name="gin_trgm_ops"),
                name="publisher_alt_names_trgm_idx",
            ),
            models.Index(fields=["cv_id"], name="publisher_cv_id_idx"),
            models.Index(fields=["gcd_id"], name="publisher_gcd_id_idx"),
        ]
        ordering = ["name", "id"]


pre_save.connect(pre_save_slug, sender=Publisher, dispatch_uid="pre_save_publisher")

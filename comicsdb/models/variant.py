import contextlib
import logging

from django.core.exceptions import ObjectDoesNotExist
from django.db import models
from django.utils.translation import gettext_lazy as _
from djmoney.models.fields import MoneyField
from simple_history.models import HistoricalRecords
from sorl.thumbnail import ImageField

from comicsdb.files import avoid_overwrite, delete_file_on_commit
from comicsdb.models.issue import Issue
from comicsdb.validators import clean_upc, validate_upc_format

LOGGER = logging.getLogger(__name__)


class Variant(models.Model):
    issue = models.ForeignKey(Issue, on_delete=models.CASCADE, related_name="variants")
    image = ImageField("Variant Cover", upload_to="variants/%Y/%m/%d/")
    name = models.CharField("Name", max_length=255, blank=True)
    price = MoneyField("Price", max_digits=8, decimal_places=2, blank=True, null=True)
    sku = models.CharField("Distributor SKU", max_length=12, blank=True)
    upc = models.CharField("UPC Code", max_length=20, blank=True, validators=[validate_upc_format])
    history = HistoricalRecords()

    class Meta:
        ordering = ["issue", "name"]
        verbose_name = _("variant")

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs) -> None:
        # Let's delete the original image if we're replacing it by uploading a new one.
        replaced = None
        with contextlib.suppress(ObjectDoesNotExist):
            this = Variant.objects.get(id=self.id)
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

    def clean(self) -> None:
        super().clean()
        # The issue can be unset, e.g. on an unsaved variant with no issue assigned yet.
        if issue := getattr(self, "issue", None):
            clean_upc(self.upc, issue.cover_date)

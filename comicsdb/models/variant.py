from django.db import models
from django.utils.translation import gettext_lazy as _
from djmoney.models.fields import MoneyField
from simple_history.models import HistoricalRecords
from sorl.thumbnail import ImageField

from comicsdb.files import ReplaceImageMixin
from comicsdb.models.issue import Issue
from comicsdb.validators import clean_upc, validate_upc_format

# Most variants an issue can have. The issue form posts 8 fields for each, and Django refuses
# a request with more than DATA_UPLOAD_MAX_NUMBER_FIELDS (1000) of them with a bare 400 (#770).
MAX_VARIANTS = 100
TOO_MANY_VARIANTS = _("An issue can't have more than %(max)s variant covers.")


class Variant(ReplaceImageMixin, models.Model):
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

    def clean(self) -> None:
        super().clean()
        # The issue can be unset, e.g. on an unsaved variant with no issue assigned yet.
        if issue := getattr(self, "issue", None):
            clean_upc(self.upc, issue.cover_date)

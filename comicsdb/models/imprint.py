from django.contrib.contenttypes.fields import GenericRelation
from django.contrib.postgres.indexes import GinIndex, OpClass
from django.contrib.postgres.lookups import Unaccent
from django.db import models
from django.db.models.functions import Upper
from django.db.models.signals import pre_save
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from simple_history.models import HistoricalRecords
from sorl.thumbnail import ImageField

from comicsdb.files import ReplaceImageMixin
from comicsdb.models.attribution import Attribution
from comicsdb.models.common import CommonInfo, pre_save_slug
from comicsdb.models.publisher import Publisher
from users.models import CustomUser


class Imprint(ReplaceImageMixin, CommonInfo):
    publisher = models.ForeignKey(Publisher, on_delete=models.CASCADE, related_name="imprints")
    founded = models.PositiveSmallIntegerField(_("Year Founded"), null=True, blank=True)
    image = ImageField("Logo", upload_to="imprint/%Y/%m/%d", null=True, blank=True)
    attribution = GenericRelation(Attribution, related_query_name="imprints")
    created_by = models.ForeignKey(
        CustomUser, default=1, on_delete=models.SET_DEFAULT, related_name="imprints_created"
    )
    edited_by = models.ForeignKey(
        CustomUser, default=1, on_delete=models.SET_DEFAULT, related_name="imprints_edited"
    )
    history = HistoricalRecords()

    def get_absolute_url(self):
        return reverse("imprint:detail", args=[self.slug])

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
                name="imprint_name_unaccent_trgm_idx",
            ),
            models.Index(fields=["cv_id"], name="imprint_cv_id_idx"),
            models.Index(fields=["gcd_id"], name="imprint_gcd_id_idx"),
        ]
        ordering = ["name", "id"]


pre_save.connect(pre_save_slug, sender=Imprint, dispatch_uid="pre_save_imprint")

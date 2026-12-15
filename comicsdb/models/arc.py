from django.contrib.contenttypes.fields import GenericRelation
from django.contrib.postgres.indexes import GinIndex, OpClass
from django.contrib.postgres.lookups import Unaccent
from django.db import models
from django.db.models.functions import Upper
from django.db.models.signals import pre_save
from django.urls import reverse
from simple_history.models import HistoricalRecords
from sorl.thumbnail import ImageField

from comicsdb.files import ReplaceImageMixin
from comicsdb.models.attribution import Attribution
from comicsdb.models.common import CommonInfo, pre_save_slug
from users.models import CustomUser


class Arc(ReplaceImageMixin, CommonInfo):
    image = ImageField(upload_to="arc/%Y/%m/%d/", blank=True)
    attribution = GenericRelation(Attribution, related_query_name="arcs")
    created_by = models.ForeignKey(
        CustomUser, default=1, on_delete=models.SET_DEFAULT, related_name="arcs_created"
    )
    edited_by = models.ForeignKey(
        CustomUser, default=1, on_delete=models.SET_DEFAULT, related_name="arcs_edited"
    )
    history = HistoricalRecords()

    def get_absolute_url(self):
        return reverse("arc:detail", args=[self.slug])

    def __str__(self) -> str:
        return self.name

    class Meta:
        indexes = [
            GinIndex(
                OpClass(Upper(Unaccent("name")), name="gin_trgm_ops"),
                name="arc_name_unaccent_trgm_idx",
            ),
            models.Index(fields=["cv_id"], name="arc_cv_id_idx"),
            models.Index(fields=["gcd_id"], name="arc_gcd_id_idx"),
        ]
        ordering = ["name", "id"]


pre_save.connect(pre_save_slug, sender=Arc, dispatch_uid="pre_save_arc")

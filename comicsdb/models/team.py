from django.contrib.contenttypes.fields import GenericRelation
from django.contrib.postgres.indexes import GinIndex, OpClass
from django.contrib.postgres.lookups import Unaccent
from django.db import models
from django.db.models.functions import Upper
from django.db.models.signals import pre_save
from django.urls import reverse
from sorl.thumbnail import ImageField

from comicsdb.files import ReplaceImageMixin
from comicsdb.models.attribution import Attribution
from comicsdb.models.common import CommonInfo, pre_save_slug
from comicsdb.models.creator import Creator
from comicsdb.models.history import M2MHistoricalRecords
from comicsdb.models.universe import Universe
from users.models import CustomUser


class Team(ReplaceImageMixin, CommonInfo):
    image = ImageField(upload_to="team/%Y/%m/%d/", blank=True)
    creators = models.ManyToManyField(Creator, blank=True, related_name="teams")
    universes = models.ManyToManyField(Universe, blank=True, related_name="teams")
    attribution = GenericRelation(Attribution, related_query_name="teams")
    created_by = models.ForeignKey(
        CustomUser, default=1, on_delete=models.SET_DEFAULT, related_name="teams_created"
    )
    edited_by = models.ForeignKey(
        CustomUser, default=1, on_delete=models.SET_DEFAULT, related_name="teams_edited"
    )
    history = M2MHistoricalRecords(m2m_fields=[creators, universes])

    def get_absolute_url(self):
        return reverse("team:detail", args=[self.slug])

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
                name="team_name_unaccent_trgm_idx",
            ),
            models.Index(fields=["cv_id"], name="team_cv_id_idx"),
            models.Index(fields=["gcd_id"], name="team_gcd_id_idx"),
        ]
        ordering = ["name", "id"]


pre_save.connect(pre_save_slug, sender=Team, dispatch_uid="pre_save_team")

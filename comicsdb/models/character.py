from django.contrib.contenttypes.fields import GenericRelation
from django.contrib.postgres.fields import ArrayField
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
from comicsdb.models.team import Team
from comicsdb.models.universe import Universe
from users.models import CustomUser


class Character(ReplaceImageMixin, CommonInfo):
    image = ImageField(upload_to="character/%Y/%m/%d/", blank=True)
    alias = ArrayField(models.CharField(max_length=100), blank=True, default=list)
    creators = models.ManyToManyField(Creator, blank=True, related_name="characters")
    teams = models.ManyToManyField(Team, blank=True, related_name="characters")
    universes = models.ManyToManyField(Universe, blank=True, related_name="characters")
    attribution = GenericRelation(Attribution, related_query_name="characters")
    created_by = models.ForeignKey(
        CustomUser, default=1, on_delete=models.SET_DEFAULT, related_name="characters_created"
    )
    edited_by = models.ForeignKey(
        CustomUser, default=1, on_delete=models.SET_DEFAULT, related_name="characters_edited"
    )
    history = M2MHistoricalRecords(m2m_fields=[creators, teams, universes])

    def get_absolute_url(self):
        return reverse("character:detail", args=[self.slug])

    @property
    def first_appearance(self):
        return (
            self.issues.select_related("series")
            .order_by("cover_date", "store_date", "series__sort_name", "number", "id")
            .first()
        )

    @property
    def recent_appearances(self):
        return self.issues.order_by("-cover_date")[:5]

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
                name="character_name_trgm_idx",
            ),
            models.Index(fields=["cv_id"], name="character_cv_id_idx"),
            models.Index(fields=["gcd_id"], name="character_gcd_id_idx"),
        ]
        ordering = ["name", "id"]


pre_save.connect(pre_save_slug, sender=Character, dispatch_uid="pre_save_character")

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
from sorl.thumbnail import ImageField

from comicsdb.files import avoid_overwrite, delete_file_on_commit
from comicsdb.models.attribution import Attribution
from comicsdb.models.common import CommonInfo, pre_save_slug
from comicsdb.models.creator import Creator
from comicsdb.models.history import M2MHistoricalRecords
from comicsdb.models.team import Team
from comicsdb.models.universe import Universe
from users.models import CustomUser

LOGGER = logging.getLogger(__name__)


class Character(CommonInfo):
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

    def save(self, *args, **kwargs) -> None:
        # Let's delete the original image if we're replacing it by uploading a new one.
        replaced = None
        with contextlib.suppress(ObjectDoesNotExist):
            this = Character.objects.get(id=self.id)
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
        return reverse("character:detail", args=[self.slug])

    @property
    def first_appearance(self):
        return self.issues.order_by("cover_date").first()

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

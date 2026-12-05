from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Avg, Count, Max, Min, Q
from django.db.models.signals import pre_save
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from sorl.thumbnail import ImageField

from comicsdb.models.common import AbstractRating, CommonInfo, pre_save_slug
from comicsdb.models.issue import Issue
from comicsdb.models.publisher import Publisher
from metron.storage_backends import UniqueUploadTo
from users.models import CustomUser

READING_LIST_EDITOR_GROUP = "reading list editor"
METRON_USERNAME = "Metron"


class ReadingListQuerySet(models.QuerySet):
    """Shared filtering/annotation logic used by multiple reading list views."""

    def visible_to(self, user):
        """Restrict to reading lists the given user is allowed to see.

        Public lists are always visible. A user can also see their own lists.
        Staff and 'reading list editor' group members can additionally see
        lists owned by the shared 'Metron' account.
        """
        if not user.is_authenticated:
            return self.filter(is_private=False)

        is_editor = user.is_staff or user.groups.filter(name=READING_LIST_EDITOR_GROUP).exists()
        if is_editor:
            metron_user = CustomUser.objects.filter(username=METRON_USERNAME).first()
            if metron_user:
                return self.filter(Q(is_private=False) | Q(user=user) | Q(user=metron_user))

        return self.filter(Q(is_private=False) | Q(user=user))

    def manageable_by(self, user):
        """Restrict to reading lists the given user is allowed to edit.

        Mirrors ``can_manage_reading_list``: a user can manage their own lists,
        and staff and 'reading list editor' group members can also manage
        lists owned by the shared 'Metron' account.
        """
        if not user.is_authenticated:
            return self.none()

        is_editor = user.is_staff or user.groups.filter(name=READING_LIST_EDITOR_GROUP).exists()
        if is_editor:
            return self.filter(Q(user=user) | Q(user__username=METRON_USERNAME))

        return self.filter(user=user)

    def with_list_stats(self):
        """Annotate with issue count, rating stats, and cover-date year range."""
        return self.annotate(
            issue_count=Count("issues", distinct=True),
            average_rating=Avg("ratings__rating"),
            rating_count=Count("ratings", distinct=True),
            start_year_annotated=Min("reading_list_items__issue__cover_date__year"),
            end_year_annotated=Max("reading_list_items__issue__cover_date__year"),
        )


class ReadingList(CommonInfo):
    """Model for user-created reading lists of comic issues.

    Each reading list is owned by a single user who has exclusive
    edit permissions for that list.
    """

    objects = ReadingListQuerySet.as_manager()

    class ListType(models.TextChoices):
        """Reading list type choices."""

        CREATOR = "CREATOR", _("Creator")
        EVENT = "EVENT", _("Event")
        STORY = "STORY", _("Story")
        CHARACTERS = "CHARACTERS", _("Characters")
        TEAMS = "TEAMS", _("Teams")
        MASTER = "MASTER", _("Master")

    class AttributionSource(models.TextChoices):
        """Source attribution choices."""

        CBRO = "CBRO", _("Comic Book Reading Orders")
        CMRO = "CMRO", _("Complete Marvel Reading Orders")
        CBH = "CBH", _("Comic Book Herald")
        CBT = "CBT", _("Comic Book Treasury")
        MG = "MG", _("Marvel Guides")
        HTLC = "HTLC", _("How To Love Comics")
        LOCG = "LOCG", _("League of ComicGeeks")
        OTHER = "OTHER", _("Other")

    user = models.ForeignKey(
        CustomUser,
        on_delete=models.CASCADE,
        related_name="reading_lists",
        help_text=_("The user who owns this reading list"),
    )
    is_private = models.BooleanField(
        default=False,
        help_text=_("Whether this list is private (only visible to the owner)"),
    )
    list_type = models.CharField(
        max_length=10,
        choices=ListType.choices,
        default=ListType.EVENT,
        help_text=_("The type of reading list"),
    )
    attribution_source = models.CharField(
        max_length=10,
        choices=AttributionSource.choices,
        blank=True,
        help_text=_("Source where this reading list information was obtained"),
    )
    attribution_url = models.URLField(
        blank=True,
        help_text=_("URL of the specific page where this reading list was obtained"),
    )
    image = ImageField(upload_to=UniqueUploadTo("reading_list/%Y/%m/%d/"), blank=True)
    issues = models.ManyToManyField(
        Issue,
        through="ReadingListItem",
        related_name="in_reading_lists",
        blank=True,
    )
    previous = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text=_("The reading list that comes before this one in a reading order"),
    )
    next = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text=_("The reading list that comes after this one in a reading order"),
    )

    class Meta:
        ordering = ["name", "attribution_source", "user"]
        unique_together = ["user", "name", "attribution_source"]

    def __str__(self) -> str:
        result = f"{self.user.username}: {self.name}"
        if self.attribution_source:
            result += f" ({self.get_attribution_source_display()})"  # type: ignore[attr-defined]
        return result

    def clean(self):
        super().clean()
        if self.previous_id and self.previous_id == self.pk:
            raise ValidationError(
                {"previous": _("A reading list cannot be its own previous list.")}
            )
        if self.next_id and self.next_id == self.pk:
            raise ValidationError({"next": _("A reading list cannot be its own next list.")})
        if self.previous_id and self.next_id and self.previous_id == self.next_id:
            raise ValidationError(_("The previous and next reading lists must be different."))

    def save(self, *args, **kwargs):
        old_previous_id = None
        old_next_id = None
        if self.pk:
            old = ReadingList.objects.filter(pk=self.pk).values("previous_id", "next_id").first()
            if old:
                old_previous_id, old_next_id = old["previous_id"], old["next_id"]

        super().save(*args, **kwargs)

        # Keep the reverse side of the previous/next relationship in sync, so
        # linking A -> next=B also links B -> previous=A (and vice versa).
        if self.next_id != old_next_id:
            if old_next_id:
                ReadingList.objects.filter(pk=old_next_id, previous_id=self.pk).update(
                    previous=None
                )
            if self.next_id:
                ReadingList.objects.filter(pk=self.next_id).exclude(previous_id=self.pk).update(
                    previous=self
                )

        if self.previous_id != old_previous_id:
            if old_previous_id:
                ReadingList.objects.filter(pk=old_previous_id, next_id=self.pk).update(next=None)
            if self.previous_id:
                ReadingList.objects.filter(pk=self.previous_id).exclude(next_id=self.pk).update(
                    next=self
                )

    def get_absolute_url(self):
        return reverse("reading-list:detail", args=[self.slug])

    def get_visible_nav(self, user) -> tuple[ReadingList | None, ReadingList | None]:
        """Return (previous, next), with any list ``user`` isn't allowed to see as None.

        A linked list can be private (e.g. made private after being linked), so its
        name and URL must not be shown to viewers who can't see the list itself.
        """
        linked_ids = [pk for pk in (self.previous_id, self.next_id) if pk]
        if not linked_ids:
            return None, None
        visible_ids = set(
            ReadingList.objects.filter(pk__in=linked_ids)
            .visible_to(user)
            .values_list("pk", flat=True)
        )
        previous = self.previous if self.previous_id in visible_ids else None
        next_list = self.next if self.next_id in visible_ids else None
        return previous, next_list

    @property
    def start_year(self) -> int | None:
        """Get the earliest year from the reading list's issues."""
        earliest_issue = (
            self.reading_list_items.select_related("issue").order_by("issue__cover_date").first()
        )
        return earliest_issue.issue.cover_date.year if earliest_issue else None

    @property
    def end_year(self) -> int | None:
        """Get the latest year from the reading list's issues."""
        latest_issue = (
            self.reading_list_items.select_related("issue").order_by("-issue__cover_date").first()
        )
        return latest_issue.issue.cover_date.year if latest_issue else None

    @property
    def publishers(self):
        """Get all unique publishers from the reading list's issues."""
        return (
            Publisher.objects.filter(series__issues__reading_list_items__reading_list=self)
            .distinct()
            .order_by("name")
        )


class ReadingListItem(models.Model):
    """Through model for ordering issues within a reading list."""

    class IssueType(models.TextChoices):
        """Issue type choices for reading list items."""

        PROLOGUE = "PROLOGUE", _("Prologue")
        CORE = "CORE", _("Core Issue")
        TIE_IN = "TIE_IN", _("Tie-In")
        EPILOGUE = "EPILOGUE", _("Epilogue")

    reading_list = models.ForeignKey(
        ReadingList,
        on_delete=models.CASCADE,
        related_name="reading_list_items",
    )
    issue = models.ForeignKey(
        Issue,
        on_delete=models.CASCADE,
        related_name="reading_list_items",
    )
    order = models.PositiveIntegerField(
        default=1,
        help_text=_("Position of this issue in the reading list"),
    )
    issue_type = models.CharField(
        max_length=10,
        choices=IssueType.choices,
        blank=True,
        help_text=_("Optional categorization of this issue's role in the reading list"),
    )

    class Meta:
        ordering = ["reading_list", "order"]
        unique_together = ["reading_list", "issue"]
        indexes = [
            models.Index(fields=["reading_list", "order"], name="reading_list_order_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.reading_list.name} - {self.issue} (Order: {self.order})"


class ReadingListRating(AbstractRating):
    """User ratings for reading lists."""

    reading_list = models.ForeignKey(
        ReadingList,
        on_delete=models.CASCADE,
        related_name="ratings",
    )
    user = models.ForeignKey(
        CustomUser,
        on_delete=models.CASCADE,
        related_name="reading_list_ratings",
    )

    class Meta:
        unique_together = ["reading_list", "user"]
        indexes = [
            models.Index(fields=["reading_list", "user"]),
        ]

    def __str__(self) -> str:
        return f"{self.user.username} - {self.reading_list.name}: {self.rating}"


pre_save.connect(pre_save_slug, sender=ReadingList)

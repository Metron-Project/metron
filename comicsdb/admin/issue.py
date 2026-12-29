from typing import Any

from django.contrib import admin, messages
from django.db.models.query import QuerySet
from django.forms import ModelForm
from django.utils.translation import gettext_lazy as _, ngettext
from simple_history.admin import SimpleHistoryAdmin
from sorl.thumbnail.admin.current import AdminImageMixin

from comicsdb.admin.util import AttributionInline, CreatedOnDateListFilter
from comicsdb.forms.issue import SolicitationFlagFormMixin
from comicsdb.models import Creator, Credits, Issue, Rating, Role, Variant
from comicsdb.models.variant import MAX_VARIANTS
from comicsdb.release_week import release_week_bounds

MAX_STORIES = 1


class FutureStoreDateListFilter(admin.SimpleListFilter):
    title = "future store week"

    parameter_name = "store_date"

    def lookups(self, request: Any, model_admin: Any):
        return (("thisWeek", "This week"), ("nextWeek", "Next week"))

    def queryset(self, request: Any, queryset: QuerySet) -> QuerySet | None:
        match self.value():
            case "thisWeek":
                week_offset = 0
            case "nextWeek":
                week_offset = 1
            case _:
                return None
        return queryset.filter(store_date__range=release_week_bounds(week_offset))


class CreditsInline(admin.TabularInline):
    model = Credits
    autocomplete_fields = ["creator"]
    extra = 1


class VariantInline(admin.TabularInline):
    model = Variant
    extra = 1
    max_num = MAX_VARIANTS


class IssueAdminForm(SolicitationFlagFormMixin, ModelForm):
    class Meta:
        model = Issue
        # The admin builds the form from `IssueAdmin.fieldsets`; these are the fields `clean()`
        # relies on.
        fields = ("desc", "desc_is_solicitation")
        help_texts = {
            "desc_is_solicitation": _(
                "Check if the description is the publisher's solicitation text. Changing the "
                "description clears this; if the new description is also a solicitation, "
                "check it again and save once more."
            ),
        }


@admin.register(Issue)
class IssueAdmin(AdminImageMixin, SimpleHistoryAdmin):
    form = IssueAdminForm
    search_fields = ("series__name", "number", "alt_number")
    list_display = ("__str__", "cover_date", "store_date", "created_on")
    list_filter = (
        FutureStoreDateListFilter,
        CreatedOnDateListFilter,
        "modified",
        "store_date",
        "cover_date",
        "series__publisher",
        "desc_is_solicitation",
    )
    autocomplete_fields = ["series", "characters", "teams", "arcs", "universes", "reprints"]
    list_select_related = ("series",)
    date_hierarchy = "cover_date"
    actions = [
        "add_teen_rating",
        "add_dc_credits",
        "add_marvel_credits",
        "add_reprint_info",
        "remove_cover",
    ]
    actions_on_top = True
    # form view
    fieldsets = (
        (
            None,
            {
                "fields": (
                    "series",
                    "number",
                    "alt_number",
                    "slug",
                    "name",
                    "title",
                    "cover_date",
                    "store_date",
                    "foc_date",
                    "price",
                    "rating",
                    "sku",
                    "isbn",
                    "upc",
                    "page",
                    "desc",
                    "desc_is_solicitation",
                    "characters",
                    "teams",
                    "arcs",
                    "universes",
                    "reprints",
                    "cv_id",
                    "gcd_id",
                    "image",
                    "created_by",
                    "edited_by",
                )
            },
        ),
    )
    inlines = (CreditsInline, VariantInline, AttributionInline)

    @admin.action(description="Remove cover from selected issues")
    def remove_cover(self, request, queryset) -> None:
        count = 0
        for issue in queryset:
            if issue.image:
                # Saved through Issue.save(), which deletes the old file once this commits
                # (and keeps it while an edit waits for review, so a revert can restore it).
                issue.image = None
                issue.save()
                count += 1

        self.message_user(
            request,
            ngettext("%d issue was updated.", "%d issues were updated.", count) % count,
            messages.SUCCESS,
        )

    @admin.action(description="Add current DC executive credits")
    def add_dc_credits(self, request, queryset) -> None:
        jim = Creator.objects.get(slug="jim-lee")
        marie = Creator.objects.get(slug="marie-javins")
        eic = Role.objects.get(name__iexact="editor in chief")
        pub = Role.objects.get(name__iexact="publisher")
        prez = Role.objects.get(name__iexact="president")
        chief = Role.objects.get(name__iexact="Chief Creative Officer")
        count = 0
        for i in queryset:
            modified = False
            jc, create = Credits.objects.get_or_create(issue=i, creator=jim)
            if create:
                jc.role.add(pub, chief, prez)
                modified = True
            mc, create = Credits.objects.get_or_create(issue=i, creator=marie)
            if create:
                mc.role.add(eic)
                modified = True
            if modified:
                count += 1

        self.message_user(
            request,
            ngettext(
                "%d issue was updated.",
                "%d issues were updated.",
                count,
            )
            % count,
            messages.SUCCESS,
        )

    @admin.action(description="Add current Marvel EIC")
    def add_marvel_credits(self, request, queryset) -> None:
        stephen_wacker = Creator.objects.get(slug="stephen-wacker")
        eic = Role.objects.get(name__iexact="editor in chief")
        count = 0
        for i in queryset:
            cred, create = Credits.objects.get_or_create(issue=i, creator=stephen_wacker)
            if create:
                cred.role.add(eic)
                count += 1

        self.message_user(
            request,
            ngettext(
                "%d issue was updated.",
                "%d issues were updated.",
                count,
            )
            % count,
            messages.SUCCESS,
        )

    @admin.action(description="Add info from reprints")
    def add_reprint_info(self, request, queryset) -> None:
        count = 0
        for i in queryset:
            modified = False
            all_stories = set(i.name)  # Use a set for efficient membership checking
            characters_to_add = set()
            teams_to_add = set()
            existing_characters = set(i.characters.all())
            existing_teams = set(i.teams.all())

            for reprint in i.reprints.all().order_by("cover_date"):
                if len(reprint.name) <= MAX_STORIES:
                    modified = True
                    all_stories.update(reprint.name)  # Efficiently add new stories

                    for character in reprint.characters.all():
                        if character not in existing_characters:
                            characters_to_add.add(character)

                    for team in reprint.teams.all():
                        if team not in existing_teams:
                            teams_to_add.add(team)

            if modified:
                i.name = list(all_stories)  # Convert back to list for saving
                i.characters.add(*characters_to_add)  # Bulk add characters
                i.teams.add(*teams_to_add)  # Bulk add teams
                i.save()  # Save only once per issue
                count += 1

        self.message_user(
            request,
            ngettext(
                "%d Trade Paperback was updated.",
                "%d Trade Paperbacks were updated.",
                count,
            )
            % count,
            messages.SUCCESS,
        )

    @admin.action(description="Add teen rating")
    def add_teen_rating(self, request, queryset) -> None:
        unknown = Rating.objects.get(name="Unknown")
        teen = Rating.objects.get(name="Teen")

        for qs in queryset:
            if qs.rating == unknown:
                qs.rating = teen

        count = Issue.objects.bulk_update(queryset, ["rating"], batch_size=50)

        self.message_user(
            request,
            ngettext("%d issue was updated", "%d issues were updated", count) % count,
            messages.SUCCESS,
        )

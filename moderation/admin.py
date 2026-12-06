from django.contrib import admin

from moderation.models import (
    ChangeSet,
    ContributorProfile,
    Flag,
    GuidelineIssue,
    ReviewComment,
    ScoreEvent,
)
from moderation.services import compute_tier


@admin.register(ContributorProfile)
class ContributorProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "current_tier", "stored_tier", "points", "accuracy", "modified")
    # Filters on the stored tier, which can lag behind current_tier until it is next
    # recalculated: a computed value can't be filtered in the database.
    list_filter = ("tier",)
    search_fields = ("user__username",)
    # Points and accuracy change only through score events, so the ScoreEvent ledger
    # stays complete, and the tier is computed from them.
    readonly_fields = ("current_tier", "tier", "points", "accuracy", "created_on", "modified")
    autocomplete_fields = ["user"]

    @admin.display(description="Current tier")
    def current_tier(self, obj):
        """The tier permission checks use, computed from the current settings."""
        return compute_tier(obj.points, obj.accuracy).label

    @admin.display(description="Stored tier", ordering="tier")
    def stored_tier(self, obj):
        return obj.get_tier_display()


class ReviewCommentInline(admin.TabularInline):
    model = ReviewComment
    extra = 0
    fields = ("author", "guideline", "body", "created_on")
    readonly_fields = ("created_on",)
    autocomplete_fields = ["author"]


@admin.register(ChangeSet)
class ChangeSetAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "content_type",
        "object_id",
        "contributor",
        "mode",
        "status",
        "high_impact",
        "created_on",
    )
    list_filter = ("status", "mode", "high_impact", "content_type")
    list_select_related = ("content_type", "contributor")
    search_fields = ("contributor__username", "reviewer__username")
    # The review's outcome is set by the review code, which also scores it; changed here,
    # the contributor's points and accuracy would not follow.
    readonly_fields = (
        "status",
        "reviewer",
        "reviewed_at",
        "points_awarded",
        "created_on",
        "modified",
    )
    autocomplete_fields = ["contributor"]
    inlines = [ReviewCommentInline]


@admin.register(GuidelineIssue)
class GuidelineIssueAdmin(admin.ModelAdmin):
    list_display = ("title", "url", "active")
    list_filter = ("active",)
    search_fields = ("title",)


@admin.register(Flag)
class FlagAdmin(admin.ModelAdmin):
    list_display = ("changeset", "target", "reporter", "upheld", "created_on")
    list_filter = ("target", "upheld")
    list_select_related = ("changeset__content_type", "changeset__contributor", "reporter")
    search_fields = ("reporter__username", "reason")
    # Resolving a flag applies its penalty, so that happens in the review code, not here.
    readonly_fields = ("upheld", "resolved_by", "resolved_at", "created_on")
    autocomplete_fields = ["reporter"]


@admin.register(ScoreEvent)
class ScoreEventAdmin(admin.ModelAdmin):
    """View only: events are the score ledger, written by the scoring code, which also
    applies them to the contributor's profile. One added or edited here would not be.
    """

    list_display = ("user", "reason", "points_delta", "accuracy_delta", "created_on")
    list_filter = ("reason",)
    search_fields = ("user__username",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

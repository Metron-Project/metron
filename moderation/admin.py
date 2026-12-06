from django.contrib import admin

from moderation.models import (
    ChangeSet,
    ContributorProfile,
    Flag,
    GuidelineIssue,
    ReviewComment,
    ScoreEvent,
)
from moderation.services import recalculate_tier


@admin.register(ContributorProfile)
class ContributorProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "tier", "points", "accuracy", "modified")
    list_filter = ("tier",)
    search_fields = ("user__username",)
    # The tier is computed from points and accuracy (services.recalculate_tier).
    readonly_fields = ("tier", "created_on", "modified")
    autocomplete_fields = ["user"]

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        recalculate_tier(obj)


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
    search_fields = ("contributor__username", "reviewer__username")
    readonly_fields = ("created_on", "modified")
    autocomplete_fields = ["contributor", "reviewer"]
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
    search_fields = ("reporter__username", "reason")
    readonly_fields = ("created_on",)
    autocomplete_fields = ["reporter", "resolved_by"]


@admin.register(ScoreEvent)
class ScoreEventAdmin(admin.ModelAdmin):
    list_display = ("user", "reason", "points_delta", "accuracy_delta", "created_on")
    list_filter = ("reason",)
    search_fields = ("user__username",)
    readonly_fields = ("created_on",)
    autocomplete_fields = ["user"]

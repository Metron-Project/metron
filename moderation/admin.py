from django.contrib import admin

from moderation.models import (
    ChangeSet,
    ContributorProfile,
    Flag,
    GuidelineIssue,
    Notification,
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
    list_select_related = ("user",)
    search_fields = ("user__username",)
    # Points and accuracy change only through score events, so the ScoreEvent ledger
    # stays complete, and the tier is computed from them.
    readonly_fields = ("current_tier", "tier", "points", "accuracy", "created_on", "modified")
    autocomplete_fields = ["user"]

    def get_readonly_fields(self, request, obj=None):
        # Changing the user would hand this profile's points and tier to someone else.
        if obj is not None:
            return ("user", *self.readonly_fields)
        return self.readonly_fields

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
    # A new comment's author is the staff member who adds it (ChangeSetAdmin.save_formset).
    readonly_fields = ("author", "created_on")

    # Comments can be added but not edited or removed, so each keeps its author's words.
    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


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
    # Every field is read-only: changesets are written by the moderation code. Changing
    # the outcome here would skip its scoring, the contributor would send later penalties
    # to the wrong user, and the stored form data is what an approval replays. Staff can
    # still add review comments (the inline), and superusers can delete a changeset.
    readonly_fields = tuple(
        field.name for field in ChangeSet._meta.concrete_fields if not field.primary_key
    )
    inlines = [ReviewCommentInline]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        # Deleting one also deletes its flags and comments, while any score events it led
        # to stay (unlinked), so it is limited to superusers. Not blocked outright:
        # deleting a user deletes their changesets, and the admin needs this permission
        # for each of them.
        return request.user.is_superuser and super().has_delete_permission(request, obj)

    def save_formset(self, request, form, formset, change):
        for comment_form in formset.forms:
            comment = comment_form.instance
            if isinstance(comment, ReviewComment) and comment._state.adding:
                comment.author = request.user
        super().save_formset(request, form, formset, change)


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
    # The reporter is the staff member who files the flag (save_model).
    readonly_fields = ("reporter", "upheld", "resolved_by", "resolved_at", "created_on")
    # A search box rather than a <select> of every changeset.
    autocomplete_fields = ["changeset"]

    def get_readonly_fields(self, request, obj=None):
        # Once filed, a flag must keep describing what was reported (and, once resolved,
        # what was penalised).
        if obj is not None:
            return ("changeset", "target", "reason", *self.readonly_fields)
        return self.readonly_fields

    def save_model(self, request, obj, form, change):
        if not change:
            obj.reporter = request.user
        super().save_model(request, obj, form, change)


@admin.register(ScoreEvent)
class ScoreEventAdmin(admin.ModelAdmin):
    """View only: events are the score ledger, written by the scoring code, which also
    applies them to the contributor's profile. One added or edited here would not be.

    Superusers can delete them, because deleting a user deletes their events and the
    admin needs this permission for each one.
    """

    list_display = ("user", "reason", "points_delta", "accuracy_delta", "created_on")
    list_filter = ("reason",)
    list_select_related = ("user",)
    search_fields = ("user__username",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    """View only: notifications are sent by the review code."""

    list_display = ("recipient", "kind", "changeset", "actor", "created_on", "read_at")
    list_filter = ("kind",)
    list_select_related = (
        "recipient",
        "actor",
        "changeset__content_type",
        "changeset__contributor",
    )
    search_fields = ("recipient__username",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        # Deleting a user deletes their notifications.
        return request.user.is_superuser

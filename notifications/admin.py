from django.contrib import admin

from notifications import registry
from notifications.models import Notification


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    """View only: notifications are sent by the code of the apps they come from."""

    list_display = ("recipient", "kind_label", "target_name", "actor", "created_on", "read_at")
    list_filter = ("kind",)
    list_select_related = ("recipient", "actor", "content_type")
    search_fields = ("recipient__username",)

    @admin.display(description="Kind", ordering="kind")
    def kind_label(self, obj):
        return registry.get(obj.kind).label

    @admin.display(description="About")
    def target_name(self, obj):
        if obj.content_type_id is None:
            return "-"
        return f"{obj.content_type.name} #{obj.object_id}"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        # Deleting a user deletes their notifications.
        return request.user.is_superuser

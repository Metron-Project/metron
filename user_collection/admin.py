from django.contrib import admin

from user_collection.models import CollectionItem, ReadDate


class ReadDateInline(admin.TabularInline):
    """Inline admin for read dates."""

    model = ReadDate
    extra = 1
    readonly_fields = ("created_on",)
    fields = ("read_date", "created_on")
    ordering = ("-read_date",)


@admin.register(CollectionItem)
class CollectionItemAdmin(admin.ModelAdmin):
    """Admin interface for collection items."""

    list_display = (
        "user",
        "issue",
        "quantity",
        "book_format",
        "grade",
        "grading_company",
        "purchase_date",
        "purchase_price",
        "modified",
    )
    list_filter = ("book_format", "grading_company", "purchase_date", "created_on", "modified")
    search_fields = (
        "user__username",
        "issue__series__name",
        "purchase_store",
        "storage_location",
    )
    list_select_related = ("user", "issue__series")
    ordering = ("user", "issue__series__sort_name", "issue__cover_date")
    readonly_fields = ("created_on", "modified")
    autocomplete_fields = ["user", "issue"]
    inlines = [ReadDateInline]

    def save_formset(self, request, form, formset, change):
        super().save_formset(request, form, formset, change)
        # Read dates edited in the inline bypass add_read_date/remove_read_date.
        if formset.model is ReadDate and (
            formset.new_objects or formset.changed_objects or formset.deleted_objects
        ):
            form.instance.sync_read_state()

    fieldsets = (
        (
            None,
            {"fields": ("user", "issue", "quantity", "book_format", "grade", "grading_company")},
        ),
        ("Purchase Information", {"fields": ("purchase_date", "purchase_price", "purchase_store")}),
        (
            "Reading Tracking",
            {
                "fields": ("is_read", "date_read", "rating"),
                "description": (
                    "Note: date_read is auto-synced from read dates. "
                    "Manage individual read dates below."
                ),
            },
        ),
        ("Storage", {"fields": ("storage_location", "notes")}),
        ("Timestamps", {"fields": ("created_on", "modified")}),
    )


@admin.register(ReadDate)
class ReadDateAdmin(admin.ModelAdmin):
    """Admin interface for read dates."""

    list_display = ("collection_item", "read_date", "created_on")
    list_select_related = ("collection_item__user", "collection_item__issue__series")
    list_filter = ("read_date", "created_on")
    search_fields = (
        "collection_item__user__username",
        "collection_item__issue__series__name",
    )
    readonly_fields = ("created_on",)
    autocomplete_fields = ["collection_item"]
    date_hierarchy = "read_date"
    ordering = ("-read_date",)

    # Read dates saved or deleted here bypass add_read_date/remove_read_date, so
    # each affected collection item's is_read/date_read is resynced afterwards.

    def save_model(self, request, obj, form, change):
        moved_from = form.initial.get("collection_item") if change else None
        super().save_model(request, obj, form, change)
        obj.collection_item.sync_read_state()
        if moved_from and moved_from != obj.collection_item_id:
            CollectionItem.objects.get(pk=moved_from).sync_read_state()

    def delete_model(self, request, obj):
        super().delete_model(request, obj)
        obj.collection_item.sync_read_state()

    def delete_queryset(self, request, queryset):
        item_ids = set(queryset.values_list("collection_item_id", flat=True))
        super().delete_queryset(request, queryset)
        for item in CollectionItem.objects.filter(pk__in=item_ids):
            item.sync_read_state()

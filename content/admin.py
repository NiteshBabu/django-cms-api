import json

from django.contrib import admin, messages
from django.db.models import Count, Q
from django.utils.html import format_html

from .models import (
    AuditLog,
    BlockDefinition,
    BlockField,
    ContentEntry,
    ContentField,
    ContentRevision,
    ContentType,
)


class SoftDeleteAdminMixin:
    actions = ("soft_delete_selected", "restore_selected")

    def get_queryset(self, request):
        return self.model.all_objects.all()

    @admin.action(description="Soft delete selected records")
    def soft_delete_selected(self, request, queryset):
        deleted_count, _ = queryset.delete()
        self.message_user(
            request,
            f"Soft deleted {deleted_count} record(s).",
            messages.SUCCESS
          )
  

    @admin.action(description="Restore selected records")
    def restore_selected(self, request, queryset):
        restored_count = queryset.restore()
        self.message_user(
            request,
            f"Restored {restored_count} record(s).",
            messages.SUCCESS,
        )


class BlockFieldInline(admin.TabularInline):
    model = BlockField
    extra = 0
    can_delete = False
    fields = (
        "key",
        "label",
        "field_type",
        "order",
        "required",
        "has_default",
        "default_value",
        "settings",
    )
    ordering = ("order", "id")


@admin.register(BlockDefinition)
class BlockDefinitionAdmin(SoftDeleteAdminMixin, admin.ModelAdmin):
    inlines = (BlockFieldInline,)
    list_display = (
        "name",
        "key",
        "version",
        "schema_version",
        "organization",
        "is_deleted",
    )
    list_filter = ("organization", "version", "is_deleted")
    search_fields = ("name", "key", "organization__name")
    autocomplete_fields = ("organization",)
    readonly_fields = ("schema_version", "created_at", "updated_at")
    ordering = ("organization__name", "name", "version")


class ContentFieldInline(admin.TabularInline):
    model = ContentField
    extra = 0
    can_delete = False
    fields = (
        "key",
        "label",
        "field_type",
        "order",
        "required",
        "has_default",
        "default_value",
        "settings",
    )
    ordering = ("order", "id")


@admin.register(ContentType)
class ContentTypeAdmin(SoftDeleteAdminMixin, admin.ModelAdmin):
    inlines = (ContentFieldInline,)
    list_display = (
        "name",
        "slug",
        "organization",
        "schema_version",
        "is_page",
        "active_entry_count",
        "is_deleted",
        "created_at",
        "updated_at",
    )
    list_display_links = ("name", "slug", "organization")
    list_filter = ("is_page", "is_deleted", "organization", "created_at")
    search_fields = ("name", "slug", "organization__name", "organization__slug")
    autocomplete_fields = ("organization",)
    prepopulated_fields = {"slug": ("name",)}
    readonly_fields = (
        "schema_version",
        "created_at",
        "updated_at",
        "active_entry_count",
    )
    ordering = ("organization__name", "name")
    list_select_related = ("organization",)
    save_on_top = True

    fieldsets = (
        (
            "Content type",
            {
                "fields": (
                    "name",
                    "slug",
                    "organization",
                    "is_page",
                    "schema_version",
                )
            },
        ),
        (
            "Usage",
            {"fields": ("active_entry_count",)},
        ),
        (
            "Record state",
            {
                "fields": ("is_deleted", "created_at", "updated_at"),
                "classes": ("collapse",),
            },
        ),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            _active_entry_count=Count(
                "entries",
                filter=Q(entries__is_deleted=False),
            )
        )

    @admin.display(description="Active entries", ordering="_active_entry_count")
    def active_entry_count(self, obj):
        return getattr(obj, "_active_entry_count", 0)


@admin.register(ContentEntry)
class ContentEntryAdmin(SoftDeleteAdminMixin, admin.ModelAdmin):
    list_display = (
        "title",
        "organization",
        "content_type",
        "status",
        "author",
        "published_at",
        "is_deleted",
        "created_at",
    )
    list_display_links = ("title",)
    list_filter = (
        "status",
        "is_deleted",
        "organization",
        "content_type",
        "created_at",
        "published_at",
    )
    search_fields = (
        "title",
        "slug",
        "content",
        "organization__name",
        "organization__slug", 
        "content_type__name",
        "author__username",
        "author__email",
    )
    autocomplete_fields = ("organization", "content_type", "author")
    prepopulated_fields = {"slug": ("title",)}
    readonly_fields = (
        "current_draft_revision",
        "published_revision",
        "workflow_version",
        "created_at",
        "updated_at",
    )
    date_hierarchy = "created_at"
    ordering = ("-created_at",)
    list_select_related = ("organization", "content_type", "author")
    list_per_page = 50
    save_on_top = True

    fieldsets = (
        (
            "Content",
            {"fields": ("title", "slug", "content", "data")},
        ),
        (
            "Ownership and classification",
            {"fields": ("organization", "content_type", "author")},
        ),
        (
            "Publication",
            {
                "fields": (
                    "status",
                    "current_draft_revision",
                    "published_revision",
                    "scheduled_for",
                    "published_at",
                    "workflow_version",
                )
            },
        ),
        (
            "Record state",
            {
                "fields": ("is_deleted", "created_at", "updated_at"),
                "classes": ("collapse",),
            },
        ),
    )


@admin.register(ContentRevision)
class ContentRevisionAdmin(admin.ModelAdmin):
    list_display = (
        "entry",
        "number",
        "author",
        "change_message",
        "created_at",
    )
    list_filter = ("entry__organization", "created_at")
    search_fields = ("entry__title", "author__username", "change_message")
    readonly_fields = (
        "entry",
        "number",
        "title",
        "content",
        "data",
        "schema_context",
        "author",
        "change_message",
        "created_at",
        "updated_at",
    )
    ordering = ("-created_at",)
    list_select_related = ("entry", "author")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False if obj is not None else super().has_change_permission(request)

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = (
        "created_at",
        "actor",
        "organization",
        "action",
        "resource_type",
        "resource_id",
    )
    list_display_links = ("created_at", "action")
    list_filter = (
        "action",
        "resource_type",
        "organization",
        "created_at",
    )
    search_fields = (
        "actor__username",
        "actor__email",
        "organization__name",
        "action",
        "resource_type",
        "resource_id",
    )
    readonly_fields = (
        "actor",
        "organization",
        "action",
        "resource_type",
        "resource_id",
        "formatted_metadata",
        "created_at",
        "updated_at",
    )
    date_hierarchy = "created_at"
    ordering = ("-created_at",)
    list_select_related = ("actor", "organization")
    list_per_page = 100

    fieldsets = (
        (
            "Event",
            {"fields": ("created_at", "actor", "organization", "action")},
        ),
        (
            "Resource",
            {"fields": ("resource_type", "resource_id")},
        ),
        (
            "Metadata",
            {"fields": ("formatted_metadata",)},
        ),
        (
            "Record state",
            {
                "fields": ("updated_at",),
                "classes": ("collapse",),
            },
        ),
    )

    @admin.display(description="Metadata")
    def formatted_metadata(self, obj):
        formatted = json.dumps(obj.metadata or {}, indent=2, sort_keys=True)
        return format_html(
            '<pre style="margin:0; white-space:pre-wrap">{}</pre>',
            formatted,
        )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        if obj is not None:
            return False
        return request.user.is_active and request.user.is_staff

    def has_delete_permission(self, request, obj=None):
        return False

    def get_actions(self, request):
        return {}

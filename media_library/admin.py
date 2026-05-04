from django.contrib import admin

from .models import (
    Media,
    MediaFolder,
    MediaMetadata,
    MediaProcessingJob,
    MediaUsageReference,
    MediaVariant,
)


class MediaMetadataInline(admin.StackedInline):
    model = MediaMetadata
    extra = 0
    can_delete = False
    readonly_fields = (
        "width",
        "height",
        "format",
        "color_mode",
        "page_count",
        "details",
        "created_at",
        "updated_at",
    )


class MediaVariantInline(admin.TabularInline):
    model = MediaVariant
    extra = 0
    can_delete = False
    readonly_fields = (
        "name",
        "file",
        "mime_type",
        "width",
        "height",
        "size",
        "checksum",
    )


class MediaUsageInline(admin.TabularInline):
    model = MediaUsageReference
    extra = 0
    can_delete = False
    readonly_fields = ("context", "entry", "revision", "field_path", "created_at")


@admin.register(Media)
class MediaAdmin(admin.ModelAdmin):
    inlines = (MediaMetadataInline, MediaVariantInline, MediaUsageInline)
    list_display = (
        "original_filename",
        "organization",
        "kind",
        "status",
        "size",
        "uploaded_by",
        "created_at",
        "is_deleted",
    )
    list_filter = ("organization", "kind", "status", "is_deleted")
    search_fields = ("original_filename", "title", "alt_text", "checksum")
    autocomplete_fields = ("organization", "folder", "uploaded_by")
    readonly_fields = (
        "public_id",
        "original_filename",
        "mime_type",
        "kind",
        "size",
        "checksum",
        "status",
        "processing_error",
        "uploaded_by",
        "created_at",
        "updated_at",
    )


@admin.register(MediaFolder)
class MediaFolderAdmin(admin.ModelAdmin):
    list_display = ("name", "organization", "parent", "is_deleted")
    list_filter = ("organization", "is_deleted")
    search_fields = ("name",)
    autocomplete_fields = ("organization", "parent")


@admin.register(MediaProcessingJob)
class MediaProcessingJobAdmin(admin.ModelAdmin):
    list_display = ("media", "status", "attempts", "updated_at")
    list_filter = ("status",)
    search_fields = ("media__original_filename", "media__checksum")
    readonly_fields = (
        "media",
        "status",
        "attempts",
        "last_error",
        "started_at",
        "completed_at",
        "created_at",
        "updated_at",
    )

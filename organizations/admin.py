from django.contrib import admin

from .models import Organization


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "slug",
        "owner",
        "created_at",
    )

    search_fields = (
        "name",
        "slug",
    )

# admin.site.register(Organization, OrganizationAdmin)
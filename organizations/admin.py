from django.contrib import admin

from .models import Organization, OrganizationMembership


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


@admin.register(OrganizationMembership)
class OrganizationMembershipAdmin(admin.ModelAdmin):
    list_display = (
        "organization",
        "user",
        "role",
        "created_at",
    )

    list_filter = ("role",)

    search_fields = (
        "organization__name",
        "user__username",
        "user__email",
    )


# admin.site.register(Organization, OrganizationAdmin)

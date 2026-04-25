from content.models import ContentEntry
from organizations.models import OrganizationMembership


def organization_ids_for_user(user):
    return OrganizationMembership.objects.filter(user=user).values_list(
        "organization_id",
        flat=True,
    )


def entries_visible_to_user(user, *, organization_id=None):
    queryset = ContentEntry.objects.filter(
        organization_id__in=organization_ids_for_user(user)
    )
    if organization_id is not None:
        queryset = queryset.filter(organization_id=organization_id)
    return queryset.select_related(
        "organization",
        "content_type",
        "author",
        "current_draft_revision",
        "published_revision",
    )

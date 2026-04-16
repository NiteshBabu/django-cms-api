from organizations.models import MembershipRole, OrganizationMembership


def can_create_content(
    user,
    organization,
):
    return OrganizationMembership.objects.filter(
        user=user,
        organization=organization,
        role__in=[
            MembershipRole.OWNER,
            MembershipRole.ADMIN,
            MembershipRole.EDITOR,
        ],
    ).exists()


def can_publish_content(
    user,
    organization,
):
    return OrganizationMembership.objects.filter(
        user=user,
        organization=organization,
        role__in=[
            MembershipRole.OWNER,
            MembershipRole.ADMIN,
        ],
    ).exists()

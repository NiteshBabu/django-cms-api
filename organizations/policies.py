from organizations.models import MembershipRole, OrganizationMembership

MANAGEMENT_ROLES = [MembershipRole.OWNER, MembershipRole.ADMIN]
CONTENT_WRITE_ROLES = [
    MembershipRole.OWNER,
    MembershipRole.ADMIN,
    MembershipRole.EDITOR,
]


def has_membership(user, organization, roles=None):
    if not user or not user.is_authenticated:
        return False

    queryset = OrganizationMembership.objects.filter(
        user=user,
        organization=organization,
    )
    if roles is not None:
        queryset = queryset.filter(role__in=roles)
    return queryset.exists()


def can_manage_organization(user, organization):
    return has_membership(user, organization, MANAGEMENT_ROLES)


def can_manage_memberships(user, organization):
    return has_membership(user, organization, MANAGEMENT_ROLES)


def can_create_content(user, organization):
    return has_membership(user, organization, CONTENT_WRITE_ROLES)


def can_publish_content(user, organization):
    return has_membership(
        user,
        organization,
        [MembershipRole.OWNER, MembershipRole.ADMIN],
    )

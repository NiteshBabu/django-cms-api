from django.db import transaction

from organizations import policies
from organizations.models import MembershipRole, Organization, OrganizationMembership


@transaction.atomic
def ensure_single_owner_membership(organization):
    OrganizationMembership.objects.filter(
        organization=organization,
        role=MembershipRole.OWNER,
    ).exclude(user=organization.owner).update(role=MembershipRole.ADMIN)

    membership, created = OrganizationMembership.objects.get_or_create(
        organization=organization,
        user=organization.owner,
        defaults={"role": MembershipRole.OWNER},
    )
    if not created and membership.role != MembershipRole.OWNER:
        membership.role = MembershipRole.OWNER
        membership.save(update_fields=["role", "updated_at"])
    return membership


@transaction.atomic
def create_organization(*, name, slug, owner):
    organization = Organization.objects.create(name=name, slug=slug, owner=owner)
    ensure_single_owner_membership(organization)
    return organization


def can_create_content(user, organization):
    return policies.can_create_content(user, organization)


def can_publish_content(user, organization):
    return policies.can_publish_content(user, organization)

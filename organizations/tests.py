from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APITestCase

from organizations.models import MembershipRole, Organization, OrganizationMembership


class OrganizationOwnerInvariantTests(TestCase):
    def test_creating_organization_creates_owner_membership(self):
        user = get_user_model().objects.create_user(username="owner")

        organization = Organization.objects.create(name="Acme", slug="acme", owner=user)

        membership = OrganizationMembership.objects.get(organization=organization)
        self.assertEqual(membership.user, user)
        self.assertEqual(membership.role, MembershipRole.OWNER)

    def test_changing_owner_keeps_exactly_one_owner_membership(self):
        user_model = get_user_model()
        first_owner = user_model.objects.create_user(username="first-owner")
        second_owner = user_model.objects.create_user(username="second-owner")
        organization = Organization.objects.create(
            name="Acme",
            slug="acme",
            owner=first_owner,
        )

        organization.owner = second_owner
        organization.save(update_fields=["owner"])

        owner_memberships = OrganizationMembership.objects.filter(
            organization=organization,
            role=MembershipRole.OWNER,
        )
        self.assertEqual(owner_memberships.count(), 1)
        self.assertEqual(owner_memberships.get().user, second_owner)


class OrganizationManagementAPITests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(username="owner")
        cls.admin = user_model.objects.create_user(username="admin")
        cls.viewer = user_model.objects.create_user(username="viewer")
        cls.outsider = user_model.objects.create_user(username="outsider")
        cls.new_member = user_model.objects.create_user(username="new-member")
        cls.organization = Organization.objects.create(
            name="Acme",
            slug="acme",
            owner=cls.owner,
        )
        OrganizationMembership.objects.create(
            organization=cls.organization,
            user=cls.admin,
            role=MembershipRole.ADMIN,
        )
        OrganizationMembership.objects.create(
            organization=cls.organization,
            user=cls.viewer,
            role=MembershipRole.VIEWER,
        )

    def authenticate(self, user):
        self.client.force_authenticate(user=user)

    def test_authenticated_user_can_create_organization(self):
        self.authenticate(self.outsider)

        response = self.client.post(
            "/api/management/organizations/",
            {"name": "New Org", "slug": "new-org"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        organization = Organization.objects.get(slug="new-org")
        self.assertEqual(organization.owner, self.outsider)
        self.assertTrue(
            OrganizationMembership.objects.filter(
                organization=organization,
                user=self.outsider,
                role=MembershipRole.OWNER,
            ).exists()
        )

    def test_member_only_sees_their_organizations(self):
        self.authenticate(self.viewer)

        response = self.client.get("/api/management/organizations/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], self.organization.id)

    def test_admin_can_add_membership(self):
        self.authenticate(self.admin)

        response = self.client.post(
            f"/api/management/organizations/{self.organization.id}/memberships/",
            {"user": self.new_member.id, "role": MembershipRole.EDITOR},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(
            OrganizationMembership.objects.filter(
                organization=self.organization,
                user=self.new_member,
                role=MembershipRole.EDITOR,
            ).exists()
        )

    def test_viewer_cannot_manage_memberships(self):
        self.authenticate(self.viewer)

        response = self.client.get(
            f"/api/management/organizations/{self.organization.id}/memberships/"
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertIn("errors", response.data)

    def test_owner_membership_cannot_be_deleted(self):
        self.authenticate(self.owner)
        membership = OrganizationMembership.objects.get(
            organization=self.organization,
            user=self.owner,
        )

        response = self.client.delete(
            f"/api/management/organizations/{self.organization.id}/memberships/"
            f"{membership.id}/"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

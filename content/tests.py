from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from organizations.models import (
    MembershipRole,
    Organization,
    OrganizationMembership,
)

from .models import AuditLog, ContentEntry, ContentStatus, ContentType


class ContentAPITestCase(APITestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(username="owner", password="test-pass")
        cls.admin = user_model.objects.create_user(username="admin", password="test-pass")
        cls.editor = user_model.objects.create_user(username="editor", password="test-pass")
        cls.viewer = user_model.objects.create_user(username="viewer", password="test-pass")
        cls.outsider = user_model.objects.create_user(
            username="outsider", password="test-pass"
        )
        cls.other_owner = user_model.objects.create_user(
            username="other-owner", password="test-pass"
        )

        cls.organization = Organization.objects.create(
            name="Acme Publishing",
            slug="acme-publishing",
            owner=cls.owner,
        )
        cls.other_organization = Organization.objects.create(
            name="Other Publishing",
            slug="other-publishing",
            owner=cls.other_owner,
        )

        for user, role in (
            (cls.owner, MembershipRole.OWNER),
            (cls.admin, MembershipRole.ADMIN),
            (cls.editor, MembershipRole.EDITOR),
            (cls.viewer, MembershipRole.VIEWER),
        ):
            OrganizationMembership.objects.update_or_create(
                organization=cls.organization,
                user=user,
                defaults={"role": role},
            )

        OrganizationMembership.objects.update_or_create(
            organization=cls.other_organization,
            user=cls.other_owner,
            defaults={"role": MembershipRole.OWNER},
        )

        cls.article_type = ContentType.objects.create(
            name="Article",
            slug="article",
            organization=cls.organization,
        )
        cls.other_article_type = ContentType.objects.create(
            name="Other Article",
            slug="other-article",
            organization=cls.other_organization,
        )

    def create_entry(self, *, organization=None, content_type=None, author=None, **kwargs):
        organization = organization or self.organization
        content_type = content_type or self.article_type
        author = author or self.owner
        defaults = {
            "title": "Test article",
            "slug": "test-article",
            "content": "Test content",
            "organization": organization,
            "content_type": content_type,
            "author": author,
        }
        defaults.update(kwargs)
        return ContentEntry.objects.create(**defaults)

    def authenticate(self, user):
        self.client.force_authenticate(user=user)


class ContentEntryListAPITests(ContentAPITestCase):
    def test_authentication_is_required(self):
        response = self.client.get("/api/content/entries/")

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_member_only_sees_entries_from_their_organizations(self):
        visible_entry = self.create_entry()
        self.create_entry(
            organization=self.other_organization,
            content_type=self.other_article_type,
            author=self.other_owner,
            title="Private article",
            slug="private-article",
        )
        self.authenticate(self.viewer)

        response = self.client.get("/api/content/entries/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([entry["id"] for entry in response.data], [visible_entry.id])

    def test_soft_deleted_entries_are_not_returned(self):
        visible_entry = self.create_entry()
        self.create_entry(title="Deleted", slug="deleted", is_deleted=True)
        self.authenticate(self.viewer)

        response = self.client.get("/api/content/entries/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([entry["id"] for entry in response.data], [visible_entry.id])


class ContentEntryCreateAPITests(ContentAPITestCase):
    def payload(self, **overrides):
        data = {
            "title": "New article",
            "slug": "new-article",
            "content": "New content",
            "content_type": self.article_type.id,
            "organization": self.organization.id,
        }
        data.update(overrides)
        return data

    def test_authentication_is_required(self):
        response = self.client.post(
            "/api/content/entries/create/", self.payload(), format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_editor_can_create_content_and_is_recorded_as_author(self):
        self.authenticate(self.editor)

        response = self.client.post(
            "/api/content/entries/create/", self.payload(), format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        entry = ContentEntry.objects.get(slug="new-article")
        self.assertEqual(entry.author, self.editor)
        self.assertEqual(entry.status, ContentStatus.DRAFT)

    def test_viewer_cannot_create_content(self):
        self.authenticate(self.viewer)

        response = self.client.post(
            "/api/content/entries/create/", self.payload(), format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["errors"][0]["attr"], "organization")
        self.assertFalse(ContentEntry.objects.filter(slug="new-article").exists())

    def test_non_member_cannot_create_content(self):
        self.authenticate(self.outsider)

        response = self.client.post(
            "/api/content/entries/create/", self.payload(), format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["errors"][0]["attr"], "organization")
        self.assertFalse(ContentEntry.objects.filter(slug="new-article").exists())

    def test_content_type_must_belong_to_selected_organization(self):
        self.authenticate(self.editor)

        response = self.client.post(
            "/api/content/entries/create/",
            self.payload(content_type=self.other_article_type.id),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["errors"][0]["attr"], "content_type")
        self.assertFalse(ContentEntry.objects.filter(slug="new-article").exists())


class ManagementContentEntryV1APITests(ContentAPITestCase):
    def test_organization_query_parameter_is_required(self):
        self.authenticate(self.viewer)

        response = self.client.get("/api/management/entries/")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["errors"][0]["attr"], "organization")

    def test_list_is_explicitly_scoped_and_paginated(self):
        visible_entry = self.create_entry()
        self.create_entry(
            organization=self.other_organization,
            content_type=self.other_article_type,
            author=self.other_owner,
            title="Private article",
            slug="private-api-article",
        )
        self.authenticate(self.viewer)

        response = self.client.get(
            f"/api/management/entries/?organization={self.organization.id}"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], visible_entry.id)

    def test_schema_documents_api(self):
        response = self.client.get("/api/schema/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["openapi"], "3.0.3")
        self.assertEqual(response.data["info"]["title"], "CMS API")
        self.assertIn("/api/management/entries/", response.data["paths"])
        self.assertIn("/api/delivery/entries/", response.data["paths"])
        self.assertIn("jwtAuth", response.data["components"]["securitySchemes"])


class DeliveryContentEntryV1APITests(ContentAPITestCase):
    def test_delivery_returns_only_published_content(self):
        draft_entry = self.create_entry(slug="draft-entry")
        published_entry = self.create_entry(
            slug="published-entry",
            status=ContentStatus.PUBLISHED,
        )

        response = self.client.get(
            f"/api/delivery/entries/?organization={self.organization.id}"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], published_entry.id)
        self.assertNotEqual(response.data["results"][0]["id"], draft_entry.id)


class PublishContentAPITests(ContentAPITestCase):
    def setUp(self):
        self.entry = self.create_entry()
        self.url = f"/api/content/entries/{self.entry.id}/publish/"

    def test_authentication_is_required(self):
        response = self.client.post(self.url, format="json")

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_owner_can_publish_and_action_is_audited(self):
        self.authenticate(self.owner)

        response = self.client.post(self.url, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, ContentStatus.PUBLISHED)
        self.assertIsNotNone(self.entry.published_at)

        audit_log = AuditLog.objects.get(
            action="content_published",
            resource_type="content_entry",
            resource_id=self.entry.id,
        )
        self.assertEqual(audit_log.actor, self.owner)
        self.assertEqual(audit_log.organization, self.organization)

    def test_audit_logs_are_append_only(self):
        self.authenticate(self.owner)
        self.client.post(self.url, format="json")
        audit_log = AuditLog.objects.get()

        with self.assertRaises(TypeError):
            audit_log.delete()

        audit_log.action = "tampered"
        with self.assertRaises(TypeError):
            audit_log.save()

        with self.assertRaises(TypeError):
            AuditLog.objects.filter(pk=audit_log.pk).delete()

        with self.assertRaises(TypeError):
            AuditLog.objects.filter(pk=audit_log.pk).update(action="tampered")

    def test_admin_can_publish(self):
        self.authenticate(self.admin)

        response = self.client.post(self.url, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, ContentStatus.PUBLISHED)

    def test_editor_cannot_publish(self):
        self.authenticate(self.editor)

        response = self.client.post(self.url, format="json")

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, ContentStatus.DRAFT)
        self.assertFalse(AuditLog.objects.exists())

    def test_non_member_cannot_publish(self):
        self.authenticate(self.outsider)

        response = self.client.post(self.url, format="json")

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, ContentStatus.DRAFT)

    def test_unknown_entry_returns_not_found(self):
        self.authenticate(self.owner)

        response = self.client.post("/api/content/entries/999999/publish/", format="json")

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

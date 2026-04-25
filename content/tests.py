from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from organizations.models import (
    MembershipRole,
    Organization,
    OrganizationMembership,
)

from .models import (
    AuditLog,
    ContentEntry,
    ContentField,
    ContentRevision,
    ContentStatus,
    ContentType,
)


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
        self.assertIn("/api/management/entries/", response.data["paths"])
        self.assertIn("/api/delivery/entries/", response.data["paths"])
        self.assertIn("jwtAuth", response.data["components"]["securitySchemes"])


class DeliveryContentEntryV1APITests(ContentAPITestCase):
    def test_delivery_returns_only_published_content(self):
        draft_entry = self.create_entry(slug="draft-entry")
        published_entry = self.create_entry(slug="published-entry")
        self.authenticate(self.owner)
        publish_response = self.client.post(
            f"/api/management/entries/{published_entry.id}/publish/",
            {},
            format="json",
        )
        self.assertEqual(publish_response.status_code, status.HTTP_200_OK)
        self.client.force_authenticate(user=None)

        response = self.client.get(
            f"/api/delivery/entries/?organization={self.organization.id}"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], published_entry.id)
        self.assertNotEqual(response.data["results"][0]["id"], draft_entry.id)


class DocumentSchemaTests(ContentAPITestCase):
    def create_field(self, **overrides):
        values = {
            "content_type": self.article_type,
            "key": "headline",
            "label": "Headline",
            "field_type": "text",
            "required": True,
            "settings": {"min_length": 3, "max_length": 100},
        }
        values.update(overrides)
        return ContentField.objects.create(**values)

    def test_schema_version_increases_when_field_is_added_and_changed(self):
        self.assertEqual(self.article_type.schema_version, 1)

        field = self.create_field()
        self.assertEqual(self.article_type.schema_version, 2)

        field.label = "Article headline"
        field.save()
        self.assertEqual(self.article_type.schema_version, 3)

    def test_defaults_are_applied_to_structured_entry_data(self):
        self.create_field(
            required=False,
            has_default=True,
            default_value="Untitled",
            settings={},
        )

        entry = self.create_entry(slug="default-data", data={})

        self.assertEqual(entry.data, {"headline": "Untitled"})
        self.assertEqual(entry.content, "Test content")

    def test_field_validation_errors_are_addressable(self):
        self.create_field()
        self.authenticate(self.editor)

        response = self.client.post(
            "/api/management/entries/create/",
            {
                "title": "Invalid",
                "slug": "invalid-structured-entry",
                "content_type": self.article_type.id,
                "organization": self.organization.id,
                "data": {"headline": "x"},
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["errors"][0]["attr"], "headline")
        self.assertIn("at least 3", response.data["errors"][0]["detail"])

    def test_valid_structured_entry_is_created(self):
        self.create_field()
        self.authenticate(self.editor)

        response = self.client.post(
            "/api/management/entries/create/",
            {
                "title": "Structured",
                "slug": "structured-entry",
                "content": "Legacy text remains supported",
                "content_type": self.article_type.id,
                "organization": self.organization.id,
                "data": {"headline": "A valid headline"},
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        entry = ContentEntry.objects.get(slug="structured-entry")
        self.assertEqual(entry.data["headline"], "A valid headline")
        self.assertEqual(entry.content, "Legacy text remains supported")

    def test_destructive_schema_changes_require_a_migration_strategy(self):
        field = self.create_field(required=False, settings={})
        self.create_entry(slug="populated-entry", data={"headline": "Existing"})
        field.key = "new_headline"

        with self.assertRaises(ValidationError):
            field.save()

        field.refresh_from_db()
        with self.assertRaises(ValidationError):
            field.delete()

        field.delete(migration_strategy="drop headline values")
        self.assertFalse(ContentField.objects.filter(pk=field.pk).exists())

    def test_unique_validator_is_scoped_to_document_type(self):
        self.create_field(required=False, settings={"unique": True})
        self.create_entry(slug="first-unique", data={"headline": "Same"})

        with self.assertRaises(ValidationError):
            self.create_entry(slug="second-unique", data={"headline": "Same"})

    def test_invalid_schema_configuration_and_defaults_are_rejected(self):
        with self.assertRaises(ValidationError):
            self.create_field(settings={"min_value": 1})

        with self.assertRaises(ValidationError):
            self.create_field(
                has_default=True,
                default_value=123,
                settings={},
            )

        with self.assertRaises(ValidationError):
            self.create_field(settings={"validators": ["unregistered"]})

    def test_registered_custom_validators_are_composed(self):
        from content.validation import validator_registry

        def reject_reserved(*, value, **kwargs):
            if value == "reserved":
                raise ValidationError("This value is reserved.")

        validator_registry.register("reject_reserved_test", reject_reserved)
        self.create_field(
            required=False,
            settings={"validators": ["reject_reserved_test"]},
        )

        with self.assertRaises(ValidationError):
            self.create_entry(slug="custom-invalid", data={"headline": "reserved"})

    def test_admin_can_define_document_type_and_fields_through_api(self):
        self.authenticate(self.admin)
        type_response = self.client.post(
            "/api/management/document-types/",
            {
                "name": "Product",
                "slug": "product",
                "organization": self.organization.id,
            },
            format="json",
        )
        self.assertEqual(type_response.status_code, status.HTTP_201_CREATED)

        field_response = self.client.post(
            f"/api/management/document-types/{type_response.data['id']}/fields/",
            {
                "key": "price",
                "label": "Price",
                "field_type": "number",
                "required": True,
                "settings": {"min_value": 0},
            },
            format="json",
        )

        self.assertEqual(field_response.status_code, status.HTTP_201_CREATED)
        document_type = ContentType.objects.get(pk=type_response.data["id"])
        self.assertEqual(document_type.schema_version, 2)
        self.assertEqual(document_type.fields.get().key, "price")


class EditorialWorkflowAPITests(ContentAPITestCase):
    def setUp(self):
        self.entry = self.create_entry(slug="workflow-entry", title="Original title")
        self.publish_url = f"/api/management/entries/{self.entry.id}/publish/"

    def test_api_creation_creates_attributable_initial_revision(self):
        self.authenticate(self.editor)

        response = self.client.post(
            "/api/management/entries/create/",
            {
                "title": "Revisioned entry",
                "slug": "revisioned-entry",
                "content_type": self.article_type.id,
                "organization": self.organization.id,
                "data": {},
                "change_message": "First draft",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        entry = ContentEntry.objects.get(slug="revisioned-entry")
        revision = entry.revisions.get()
        self.assertEqual(entry.current_draft_revision, revision)
        self.assertEqual(revision.author, self.editor)
        self.assertEqual(revision.change_message, "First draft")
        self.assertEqual(entry.workflow_version, 1)

    def test_editing_draft_does_not_change_published_snapshot(self):
        self.authenticate(self.owner)
        publish_response = self.client.post(self.publish_url, {}, format="json")
        self.assertEqual(publish_response.status_code, status.HTTP_200_OK)
        self.entry.refresh_from_db()
        published_revision = self.entry.published_revision

        self.authenticate(self.editor)
        draft_response = self.client.post(
            f"/api/management/entries/{self.entry.id}/draft/",
            {
                "title": "Updated draft title",
                "expected_version": self.entry.workflow_version,
                "change_message": "Update title",
            },
            format="json",
        )

        self.assertEqual(draft_response.status_code, status.HTTP_200_OK)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.title, "Updated draft title")
        self.assertEqual(self.entry.published_revision, published_revision)
        self.assertNotEqual(self.entry.current_draft_revision, published_revision)

        delivery_response = self.client.get(
            f"/api/delivery/entries/?organization={self.organization.id}"
        )
        self.assertEqual(
            delivery_response.data["results"][0]["title"],
            "Original title",
        )

    def test_stale_workflow_version_is_rejected_without_new_revision(self):
        self.authenticate(self.editor)
        revision_count = self.entry.revisions.count()

        response = self.client.post(
            f"/api/management/entries/{self.entry.id}/draft/",
            {"title": "Stale edit", "expected_version": 999},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["errors"][0]["code"], "conflict")
        self.assertEqual(self.entry.revisions.count(), revision_count)

    def test_restore_creates_new_draft_without_rewriting_history(self):
        self.authenticate(self.editor)
        first_response = self.client.post(
            f"/api/management/entries/{self.entry.id}/draft/",
            {"title": "First draft", "change_message": "First"},
            format="json",
        )
        self.assertEqual(first_response.status_code, status.HTTP_200_OK)
        self.entry.refresh_from_db()
        first_revision = self.entry.current_draft_revision

        second_response = self.client.post(
            f"/api/management/entries/{self.entry.id}/draft/",
            {
                "title": "Second draft",
                "expected_version": self.entry.workflow_version,
            },
            format="json",
        )
        self.assertEqual(second_response.status_code, status.HTTP_200_OK)
        self.entry.refresh_from_db()

        restore_response = self.client.post(
            f"/api/management/entries/{self.entry.id}/revisions/"
            f"{first_revision.id}/restore/",
            {
                "expected_version": self.entry.workflow_version,
                "change_message": "Rollback first draft",
            },
            format="json",
        )

        self.assertEqual(restore_response.status_code, status.HTTP_200_OK)
        self.entry.refresh_from_db()
        restored = self.entry.current_draft_revision
        first_revision.refresh_from_db()
        self.assertNotEqual(restored.id, first_revision.id)
        self.assertEqual(restored.title, first_revision.title)
        self.assertEqual(restored.number, 3)
        self.assertEqual(first_revision.change_message, "First")

    def test_revisions_are_immutable(self):
        self.authenticate(self.owner)
        self.client.post(self.publish_url, {}, format="json")
        revision = ContentRevision.objects.get(entry=self.entry)

        revision.title = "Tampered"
        with self.assertRaises(TypeError):
            revision.save()
        with self.assertRaises(TypeError):
            revision.delete()
        with self.assertRaises(TypeError):
            ContentRevision.objects.filter(pk=revision.pk).update(title="Tampered")

    def test_schedule_and_cancel_are_explicit_audited_transitions(self):
        self.authenticate(self.owner)
        publish_at = timezone.now() + timedelta(hours=1)

        schedule_response = self.client.post(
            f"/api/management/entries/{self.entry.id}/schedule/",
            {"publish_at": publish_at.isoformat()},
            format="json",
        )
        self.assertEqual(schedule_response.status_code, status.HTTP_200_OK)
        self.entry.refresh_from_db()
        self.assertIsNotNone(self.entry.scheduled_for)

        cancel_response = self.client.post(
            f"/api/management/entries/{self.entry.id}/schedule/cancel/",
            {"expected_version": self.entry.workflow_version},
            format="json",
        )
        self.assertEqual(cancel_response.status_code, status.HTTP_200_OK)
        self.entry.refresh_from_db()
        self.assertIsNone(self.entry.scheduled_for)
        self.assertTrue(
            AuditLog.objects.filter(action="content_publish_scheduled").exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(action="content_publish_cancelled").exists()
        )

    def test_unpublish_removes_entry_from_delivery(self):
        self.authenticate(self.owner)
        self.client.post(self.publish_url, {}, format="json")
        self.entry.refresh_from_db()

        response = self.client.post(
            f"/api/management/entries/{self.entry.id}/unpublish/",
            {"expected_version": self.entry.workflow_version},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        delivery = self.client.get(
            f"/api/delivery/entries/?organization={self.organization.id}"
        )
        self.assertEqual(delivery.data["count"], 0)

    def test_due_schedule_can_be_published_transactionally(self):
        from content.workflow import publish_scheduled, schedule

        publish_at = timezone.now() + timedelta(minutes=5)
        schedule(
            self.entry.id,
            actor=self.owner,
            publish_at=publish_at,
        )

        published = publish_scheduled(
            self.entry.id,
            now=publish_at + timedelta(seconds=1),
        )

        self.assertEqual(published.status, ContentStatus.PUBLISHED)
        self.assertIsNotNone(published.published_revision)
        self.assertIsNone(published.scheduled_for)

    def test_management_command_publishes_due_schedules(self):
        from content.workflow import schedule

        publish_at = timezone.now() + timedelta(minutes=5)
        schedule(self.entry.id, actor=self.owner, publish_at=publish_at)
        ContentEntry.objects.filter(pk=self.entry.pk).update(
            scheduled_for=timezone.now() - timedelta(seconds=1)
        )
        output = StringIO()

        call_command("publish_scheduled_content", stdout=output)

        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, ContentStatus.PUBLISHED)
        self.assertIn("Published 1 scheduled entries", output.getvalue())

    def test_workflow_rolls_back_when_audit_write_fails(self):
        from content.workflow import update_draft

        with patch("content.workflow.log_event", side_effect=RuntimeError("audit failed")):
            with self.assertRaises(RuntimeError):
                update_draft(
                    self.entry.id,
                    actor=self.editor,
                    title="Should roll back",
                )

        self.entry.refresh_from_db()
        self.assertEqual(self.entry.title, "Original title")
        self.assertFalse(self.entry.revisions.exists())

    def test_invalid_transition_fails_predictably(self):
        self.authenticate(self.owner)

        response = self.client.post(
            f"/api/management/entries/{self.entry.id}/unpublish/",
            {},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.data["errors"][0]["code"],
            "invalid_transition",
        )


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

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, ContentStatus.DRAFT)

    def test_unknown_entry_returns_not_found(self):
        self.authenticate(self.owner)

        response = self.client.post("/api/content/entries/999999/publish/", format="json")

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

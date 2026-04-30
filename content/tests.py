from datetime import timedelta
from io import StringIO
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core import signing
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import override_settings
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
    BlockDefinition,
    BlockField,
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


class BlockPageBuilderTests(ContentAPITestCase):
    def create_definition(self, key, *, version=1):
        return BlockDefinition.objects.create(
            organization=self.organization,
            name=key.replace("-", " ").title(),
            key=key,
            version=version,
        )

    def add_text_field(self, definition, key="heading", **overrides):
        values = {
            "block_definition": definition,
            "key": key,
            "label": key.title(),
            "field_type": "text",
            "required": True,
        }
        values.update(overrides)
        return BlockField.objects.create(**values)

    def add_blocks_field(self, owner, allowed, **settings):
        return BlockField.objects.create(
            block_definition=owner,
            key="children",
            label="Children",
            field_type="blocks",
            settings={"allowed_blocks": allowed, **settings},
        )

    def add_page_blocks_field(self, allowed, **settings):
        return ContentField.objects.create(
            content_type=self.article_type,
            key="sections",
            label="Sections",
            field_type="blocks",
            settings={"allowed_blocks": allowed, **settings},
        )

    def block(self, type_key, value, *, version=1, instance_id=None):
        return {
            "id": str(instance_id or uuid4()),
            "type": type_key,
            "version": version,
            "value": value,
        }

    def test_blocks_flow_through_revisions_preview_and_delivery_in_order(self):
        hero = self.create_definition("hero")
        self.add_text_field(hero)
        self.add_page_blocks_field(["hero"])
        first_id = uuid4()
        second_id = uuid4()
        blocks = [
            self.block("hero", {"heading": "First"}, instance_id=first_id),
            self.block("hero", {"heading": "Second"}, instance_id=second_id),
        ]
        self.authenticate(self.editor)

        create_response = self.client.post(
            "/api/management/entries/create/",
            {
                "title": "Block page",
                "slug": "block-page",
                "organization": self.organization.id,
                "content_type": self.article_type.id,
                "data": {"sections": blocks},
            },
            format="json",
        )
        self.assertEqual(create_response.status_code, status.HTTP_201_CREATED)
        entry = ContentEntry.objects.get(slug="block-page")
        self.assertEqual(
            [item["id"] for item in entry.current_draft_revision.data["sections"]],
            [str(first_id), str(second_id)],
        )
        self.assertIn("blocks", entry.current_draft_revision.schema_context)

        preview_token = self.client.post(
            f"/api/management/entries/{entry.id}/preview-token/",
            {},
            format="json",
        ).data["token"]
        preview = self.client.get(f"/api/preview/{preview_token}/")
        self.assertEqual(preview.data["data"]["sections"][0]["value"]["heading"], "First")

        self.authenticate(self.owner)
        self.client.post(
            f"/api/management/entries/{entry.id}/publish/",
            {},
            format="json",
        )
        self.client.force_authenticate(user=None)
        delivery = self.client.get(
            f"/api/delivery/entries/{entry.slug}/"
            f"?organization={self.organization.id}"
        )
        self.assertEqual(
            delivery.data["data"]["sections"][1]["value"]["heading"],
            "Second",
        )

    def test_unsupported_block_version_has_actionable_error(self):
        hero = self.create_definition("hero")
        self.add_text_field(hero)
        self.add_page_blocks_field(["hero"])
        self.authenticate(self.editor)

        response = self.client.post(
            "/api/management/entries/create/",
            {
                "title": "Unsupported blocks",
                "slug": "unsupported-blocks",
                "organization": self.organization.id,
                "content_type": self.article_type.id,
                "data": {
                    "sections": [
                        self.block("hero", {"heading": "Hello"}, version=99)
                    ]
                },
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Unsupported block 'hero' version 99", str(response.data))
        self.assertIn("migrate", str(response.data))

    @override_settings(BLOCKS_MAX_TOTAL_ITEMS=1)
    def test_total_block_payload_size_is_bounded(self):
        hero = self.create_definition("hero")
        self.add_text_field(hero)
        self.add_page_blocks_field(["hero"])

        with self.assertRaises(ValidationError) as context:
            self.create_entry(
                slug="too-many-blocks",
                data={
                    "sections": [
                        self.block("hero", {"heading": "First"}),
                        self.block("hero", {"heading": "Second"}),
                    ]
                },
            )

        self.assertIn("exceeds 1 total items", str(context.exception))

    def test_duplicate_instance_ids_are_rejected_as_cycles(self):
        hero = self.create_definition("hero")
        self.add_text_field(hero)
        self.add_page_blocks_field(["hero"])
        duplicate_id = uuid4()

        with self.assertRaises(ValidationError) as context:
            self.create_entry(
                slug="duplicate-blocks",
                data={
                    "sections": [
                        self.block(
                            "hero",
                            {"heading": "First"},
                            instance_id=duplicate_id,
                        ),
                        self.block(
                            "hero",
                            {"heading": "Second"},
                            instance_id=duplicate_id,
                        ),
                    ]
                },
            )

        self.assertIn("cycles are not allowed", str(context.exception))

    def test_nested_blocks_respect_configured_depth_limit(self):
        leaf = self.create_definition("leaf")
        self.add_text_field(leaf)
        middle = self.create_definition("middle")
        self.add_blocks_field(middle, ["leaf"])
        outer = self.create_definition("outer")
        self.add_blocks_field(outer, ["middle"])
        self.add_page_blocks_field(["outer"], max_depth=2)
        nested = self.block(
            "outer",
            {
                "children": [
                    self.block(
                        "middle",
                        {
                            "children": [
                                self.block("leaf", {"heading": "Too deep"})
                            ]
                        },
                    )
                ]
            },
        )

        with self.assertRaises(ValidationError) as context:
            self.create_entry(slug="deep-blocks", data={"sections": [nested]})

        self.assertIn("maximum depth of 2", str(context.exception))

    def test_allowed_block_rules_prevent_schema_cycles(self):
        first = self.create_definition("first")
        second = self.create_definition("second")
        self.add_blocks_field(first, ["second"])

        with self.assertRaises(ValidationError) as context:
            self.add_blocks_field(second, ["first"])

        self.assertIn("schema cycle", str(context.exception))

    def test_block_schema_versions_increase_deterministically(self):
        hero = self.create_definition("hero")
        self.assertEqual(hero.schema_version, 1)

        field = self.add_text_field(hero)
        self.assertEqual(hero.schema_version, 2)
        field.label = "Hero heading"
        field.save()
        self.assertEqual(hero.schema_version, 3)

    def test_used_block_schema_changes_require_migration_strategy(self):
        hero = self.create_definition("hero")
        field = self.add_text_field(hero)
        self.add_page_blocks_field(["hero"])
        self.create_entry(
            slug="used-block",
            data={"sections": [self.block("hero", {"heading": "Used"})]},
        )
        field.key = "title"

        with self.assertRaises(ValidationError):
            field.save()

        field.save(migration_strategy="rename heading to title")
        self.assertEqual(field.key, "title")

    def test_registered_block_migration_hook_transforms_values(self):
        from content.blocks import block_migrations

        block_migrations.register(
            "migration-test",
            1,
            2,
            lambda value: {"title": value["heading"]},
        )
        original = self.block("migration-test", {"heading": "Hello"})

        migrated = block_migrations.migrate(original, 2)

        self.assertEqual(migrated["version"], 2)
        self.assertEqual(migrated["value"], {"title": "Hello"})
        self.assertEqual(original["version"], 1)

    def test_admin_can_define_page_and_block_schemas_through_api(self):
        self.authenticate(self.admin)
        definition_response = self.client.post(
            "/api/management/blocks/",
            {
                "name": "Call to action",
                "key": "cta",
                "version": 1,
                "organization": self.organization.id,
            },
            format="json",
        )
        self.assertEqual(definition_response.status_code, status.HTTP_201_CREATED)
        definition_id = definition_response.data["id"]

        field_response = self.client.post(
            f"/api/management/blocks/{definition_id}/fields/",
            {
                "key": "label",
                "label": "Label",
                "field_type": "text",
                "required": True,
            },
            format="json",
        )
        page_response = self.client.post(
            "/api/management/document-types/",
            {
                "name": "Landing page",
                "slug": "landing-page",
                "organization": self.organization.id,
                "is_page": True,
            },
            format="json",
        )

        self.assertEqual(field_response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(page_response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(ContentType.objects.get(pk=page_response.data["id"]).is_page)


class HeadlessAPIContractTests(ContentAPITestCase):
    def setUp(self):
        self.entry = self.create_entry(slug="api-contract", title="Draft title")

    def publish_entry(self, entry=None):
        entry = entry or self.entry
        self.authenticate(self.owner)
        response = self.client.post(
            f"/api/management/entries/{entry.id}/publish/",
            {},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        entry.refresh_from_db()
        return entry

    def create_draft_revision(self, entry=None):
        entry = entry or self.entry
        self.authenticate(self.editor)
        response = self.client.post(
            f"/api/management/entries/{entry.id}/draft/",
            {"change_message": "Preview draft"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        entry.refresh_from_db()
        return entry

    def test_anonymous_delivery_never_returns_drafts_or_deleted_entries(self):
        published = self.create_entry(slug="published-contract")
        self.publish_entry(published)
        published.delete()
        self.client.force_authenticate(user=None)

        response = self.client.get(
            f"/api/delivery/entries/?organization={self.organization.id}"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 0)

    def test_delivery_etag_supports_conditional_requests(self):
        self.publish_entry()
        self.client.force_authenticate(user=None)
        url = f"/api/delivery/entries/?organization={self.organization.id}"

        first = self.client.get(url)
        second = self.client.get(url, HTTP_IF_NONE_MATCH=first["ETag"])

        self.assertEqual(first.status_code, status.HTTP_200_OK)
        self.assertIn("ETag", first)
        self.assertEqual(second.status_code, status.HTTP_304_NOT_MODIFIED)
        self.assertEqual(second["ETag"], first["ETag"])

    def test_etag_changes_when_a_new_revision_is_published(self):
        self.publish_entry()
        self.client.force_authenticate(user=None)
        url = f"/api/delivery/entries/?organization={self.organization.id}"
        first = self.client.get(url)

        self.authenticate(self.editor)
        self.client.post(
            f"/api/management/entries/{self.entry.id}/draft/",
            {"title": "New published title"},
            format="json",
        )
        self.authenticate(self.owner)
        self.client.post(
            f"/api/management/entries/{self.entry.id}/publish/",
            {},
            format="json",
        )
        self.client.force_authenticate(user=None)

        second = self.client.get(url, HTTP_IF_NONE_MATCH=first["ETag"])
        self.assertEqual(second.status_code, status.HTTP_200_OK)
        self.assertNotEqual(second["ETag"], first["ETag"])

    def test_delivery_detail_uses_published_revision_and_etag(self):
        self.publish_entry()
        self.client.force_authenticate(user=None)
        url = (
            f"/api/delivery/entries/{self.entry.slug}/"
            f"?organization={self.organization.id}"
        )

        response = self.client.get(url)
        cached = self.client.get(url, HTTP_IF_NONE_MATCH=response["ETag"])

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["title"], "Draft title")
        self.assertEqual(cached.status_code, status.HTTP_304_NOT_MODIFIED)

    def test_selected_fields_and_filters_are_bounded(self):
        self.publish_entry()
        self.client.force_authenticate(user=None)
        base = f"/api/delivery/entries/?organization={self.organization.id}"

        selected = self.client.get(
            f"{base}&slug={self.entry.slug}&fields=id,title"
        )
        invalid = self.client.get(f"{base}&fields=id,unknown")
        nested = self.client.get(f"{base}&expand=author.profile")

        self.assertEqual(set(selected.data["results"][0]), {"id", "title"})
        self.assertEqual(invalid.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(nested.status_code, status.HTTP_400_BAD_REQUEST)

    @override_settings(DELIVERY_MAX_EXPANSIONS=1)
    def test_relation_expansion_has_a_hard_limit(self):
        self.publish_entry()
        self.client.force_authenticate(user=None)

        response = self.client.get(
            f"/api/delivery/entries/?organization={self.organization.id}"
            "&expand=related,another"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_relation_expansion_only_returns_published_same_tenant_entries(self):
        relation_field = ContentField.objects.create(
            content_type=self.article_type,
            key="related",
            label="Related",
            field_type="relation",
        )
        target = self.create_entry(slug="relation-target")
        source = self.create_entry(
            slug="relation-source",
            data={relation_field.key: target.id},
        )
        self.publish_entry(target)
        self.publish_entry(source)
        self.client.force_authenticate(user=None)

        response = self.client.get(
            f"/api/delivery/entries/?organization={self.organization.id}"
            f"&slug={source.slug}&expand=related"
        )

        related = response.data["results"][0]["data"]["related"]
        self.assertEqual(related["id"], target.id)
        self.assertEqual(related["slug"], target.slug)

    def test_expanded_relation_revision_changes_invalidate_etag(self):
        ContentField.objects.create(
            content_type=self.article_type,
            key="related",
            label="Related",
            field_type="relation",
        )
        target = self.create_entry(slug="etag-target")
        source = self.create_entry(slug="etag-source", data={"related": target.id})
        self.publish_entry(target)
        self.publish_entry(source)
        self.client.force_authenticate(user=None)
        url = (
            f"/api/delivery/entries/?organization={self.organization.id}"
            f"&slug={source.slug}&expand=related"
        )
        first = self.client.get(url)

        self.authenticate(self.editor)
        self.client.post(
            f"/api/management/entries/{target.id}/draft/",
            {"title": "Changed related title"},
            format="json",
        )
        self.authenticate(self.owner)
        self.client.post(
            f"/api/management/entries/{target.id}/publish/",
            {},
            format="json",
        )
        self.client.force_authenticate(user=None)
        second = self.client.get(url, HTTP_IF_NONE_MATCH=first["ETag"])

        self.assertEqual(second.status_code, status.HTTP_200_OK)
        self.assertNotEqual(second["ETag"], first["ETag"])

    def test_preview_token_reads_draft_without_exposing_other_tenants(self):
        self.create_draft_revision()
        response = self.client.post(
            f"/api/management/entries/{self.entry.id}/preview-token/",
            {},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.client.force_authenticate(user=None)

        preview = self.client.get(f"/api/preview/{response.data['token']}/")
        mismatched_token = signing.dumps(
            {
                "organization_id": self.other_organization.id,
                "entry_id": self.entry.id,
                "revision_id": self.entry.current_draft_revision_id,
            },
            salt="content.preview",
        )
        mismatched = self.client.get(f"/api/preview/{mismatched_token}/")

        self.assertEqual(preview.status_code, status.HTTP_200_OK)
        self.assertEqual(preview.data["id"], self.entry.id)
        self.assertEqual(mismatched.status_code, status.HTTP_404_NOT_FOUND)

    @override_settings(PREVIEW_TOKEN_MAX_AGE=-1)
    def test_expired_preview_token_is_rejected(self):
        self.create_draft_revision()
        response = self.client.post(
            f"/api/management/entries/{self.entry.id}/preview-token/",
            {},
            format="json",
        )
        self.client.force_authenticate(user=None)

        preview = self.client.get(f"/api/preview/{response.data['token']}/")

        self.assertEqual(preview.status_code, status.HTTP_404_NOT_FOUND)

    def test_management_and_delivery_contracts_are_separate(self):
        self.publish_entry()
        management = self.client.get(
            f"/api/management/entries/{self.entry.id}/"
        )
        self.client.force_authenticate(user=None)
        delivery = self.client.get(
            f"/api/delivery/entries/{self.entry.slug}/"
            f"?organization={self.organization.id}"
        )

        self.assertIn("workflow_version", management.data)
        self.assertIn("organization", management.data)
        self.assertNotIn("workflow_version", delivery.data)
        self.assertNotIn("organization", delivery.data)

    def test_management_field_and_entry_delete_endpoints(self):
        self.authenticate(self.admin)
        document_type = ContentType.objects.create(
            name="Temporary",
            slug="temporary",
            organization=self.organization,
        )
        field = ContentField.objects.create(
            content_type=document_type,
            key="summary",
            label="Summary",
            field_type="text",
        )
        field_url = (
            f"/api/management/document-types/{document_type.id}/fields/"
            f"{field.id}/"
        )

        update = self.client.patch(
            field_url,
            {"label": "Short summary"},
            format="json",
        )
        delete_field = self.client.delete(
            f"{field_url}?migration_strategy=remove-unused-field"
        )
        self.authenticate(self.editor)
        delete_entry = self.client.delete(
            f"/api/management/entries/{self.entry.id}/"
        )

        self.assertEqual(update.status_code, status.HTTP_200_OK)
        self.assertEqual(update.data["label"], "Short summary")
        self.assertEqual(delete_field.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(delete_entry.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(ContentEntry.objects.filter(pk=self.entry.id).exists())

    def test_revision_detail_is_tenant_scoped_and_read_only(self):
        self.create_draft_revision()
        revision = self.entry.current_draft_revision

        response = self.client.get(
            f"/api/management/entries/{self.entry.id}/revisions/{revision.id}/"
        )
        mutation = self.client.delete(
            f"/api/management/entries/{self.entry.id}/revisions/{revision.id}/"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["id"], revision.id)
        self.assertEqual(mutation.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)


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

import io
import shutil
import tempfile
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings
from PIL import Image
from rest_framework import status
from rest_framework.test import APITestCase

from content.models import BlockDefinition, BlockField, ContentField, ContentType
from content.workflow import create_content_entry, publish, unpublish
from organizations.models import (
    MembershipRole,
    Organization,
    OrganizationMembership,
)

from .models import (
    Media,
    MediaFolder,
    MediaProcessingJob,
    MediaUsageReference,
    MediaVariant,
    ProcessingStatus,
    UsageContext,
)
from .services import create_media, process_media_job, queue_media_processing


class MediaLibraryTests(APITestCase):
    def setUp(self):
        self.media_root = tempfile.mkdtemp()
        self.settings_override = override_settings(MEDIA_ROOT=self.media_root)
        self.settings_override.enable()
        user_model = get_user_model()
        self.owner = user_model.objects.create_user("media-owner", password="password")
        self.editor = user_model.objects.create_user("media-editor", password="password")
        self.outsider = user_model.objects.create_user(
            "media-outsider", password="password"
        )
        self.organization = Organization.objects.create(
            name="Media Org", slug="media-org", owner=self.owner
        )
        OrganizationMembership.objects.update_or_create(
            organization=self.organization,
            user=self.owner,
            defaults={"role": MembershipRole.OWNER},
        )
        OrganizationMembership.objects.create(
            organization=self.organization,
            user=self.editor,
            role=MembershipRole.EDITOR,
        )
        self.other_organization = Organization.objects.create(
            name="Other Org", slug="other-media-org", owner=self.outsider
        )
        OrganizationMembership.objects.update_or_create(
            organization=self.other_organization,
            user=self.outsider,
            defaults={"role": MembershipRole.OWNER},
        )

    def tearDown(self):
        self.settings_override.disable()
        shutil.rmtree(self.media_root, ignore_errors=True)

    def image_upload(self, name="example.png", color="red"):
        output = io.BytesIO()
        Image.new("RGB", (640, 480), color=color).save(output, format="PNG")
        return SimpleUploadedFile(name, output.getvalue(), content_type="image/png")

    def create_image_media(self, organization=None, user=None, **kwargs):
        return create_media(
            organization=organization or self.organization,
            uploaded_by=user or self.owner,
            upload=self.image_upload(**kwargs),
            title="Example image",
            alt_text="An example",
        )

    def test_editor_uploads_and_worker_extracts_metadata_and_variants(self):
        self.client.force_authenticate(self.editor)
        response = self.client.post(
            "/api/management/media/",
            {
                "organization": self.organization.id,
                "file": self.image_upload(),
                "title": "Homepage image",
                "alt_text": "A red example image",
            },
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        media = Media.objects.get(pk=response.data["id"])
        self.assertEqual(media.status, ProcessingStatus.PENDING)
        self.assertEqual(media.checksum, response.data["checksum"])
        call_command("process_media_jobs")
        media.refresh_from_db()

        self.assertEqual(media.status, ProcessingStatus.READY)
        self.assertEqual((media.metadata.width, media.metadata.height), (640, 480))
        self.assertEqual(
            set(media.variants.values_list("name", flat=True)),
            {"thumbnail", "small", "large"},
        )
        self.assertTrue(all(item.mime_type == "image/webp" for item in media.variants.all()))

    def test_processing_is_idempotent_and_retryable(self):
        media = self.create_image_media()
        job = media.processing_job
        process_media_job(job.id)
        variant_ids = list(MediaVariant.objects.values_list("id", flat=True))
        process_media_job(job.id)
        job.refresh_from_db()
        self.assertEqual(list(MediaVariant.objects.values_list("id", flat=True)), variant_ids)
        self.assertEqual(job.attempts, 1)

        second = self.create_image_media(name="second.png", color="blue")
        with patch("media_library.services._process_media", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                process_media_job(second.processing_job.id)
        second.processing_job.refresh_from_db()
        self.assertEqual(
            second.processing_job.status,
            MediaProcessingJob.Status.FAILED,
        )
        queue_media_processing(second, force=True)
        process_media_job(second.processing_job.id)
        second.refresh_from_db()
        self.assertEqual(second.status, ProcessingStatus.READY)

    def test_duplicate_and_misleading_uploads_are_rejected(self):
        self.create_image_media()
        with self.assertRaises(ValidationError) as duplicate:
            self.create_image_media()
        self.assertIn("already been uploaded", str(duplicate.exception))

        misleading = SimpleUploadedFile(
            "not-really.png",
            b"%PDF-1.4\ncontent\n%%EOF",
            content_type="image/png",
        )
        with self.assertRaises(ValidationError) as mismatch:
            create_media(
                organization=self.organization,
                uploaded_by=self.owner,
                upload=misleading,
            )
        self.assertIn("does not match", str(mismatch.exception))

    def test_upload_size_and_filename_are_bounded(self):
        with override_settings(MEDIA_MAX_UPLOAD_SIZE=10):
            with self.assertRaises(ValidationError) as too_large:
                self.create_image_media()
        self.assertIn("maximum upload size", str(too_large.exception))

        with override_settings(MEDIA_MAX_IMAGE_PIXELS=100):
            with self.assertRaises(ValidationError) as too_many_pixels:
                self.create_image_media()
        self.assertIn("pixel limit", str(too_many_pixels.exception))

        class UnsafeUpload:
            name = "../escape.png"

            def chunks(self):
                yield b"unsafe"

        with self.assertRaises(ValidationError) as filename:
            create_media(
                organization=self.organization,
                uploaded_by=self.owner,
                upload=UnsafeUpload(),
            )
        self.assertIn("Filename", str(filename.exception))

    def test_media_and_folder_queries_are_tenant_isolated(self):
        folder = MediaFolder.objects.create(
            organization=self.organization,
            name="Website",
        )
        media = self.create_image_media()
        other = self.create_image_media(
            organization=self.other_organization,
            user=self.outsider,
            name="other.png",
            color="green",
        )
        self.client.force_authenticate(self.owner)

        listing = self.client.get(
            f"/api/management/media/?organization={self.organization.id}"
        )
        cross_tenant = self.client.get(
            f"/api/management/media/{other.id}/"
        )
        invalid_folder = self.client.patch(
            f"/api/management/media/{media.id}/",
            {"folder": MediaFolder.objects.create(
                organization=self.other_organization,
                name="Other",
            ).id},
            format="json",
        )

        self.assertEqual(listing.status_code, status.HTTP_200_OK)
        self.assertEqual([item["id"] for item in listing.data["results"]], [media.id])
        self.assertEqual(cross_tenant.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(invalid_folder.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(folder.organization, self.organization)

    def test_usage_tracks_drafts_and_publication_and_guards_deletion(self):
        media = self.create_image_media()
        process_media_job(media.processing_job.id)
        document_type = ContentType.objects.create(
            organization=self.organization,
            name="Gallery",
            slug="gallery",
        )
        ContentField.objects.create(
            content_type=document_type,
            key="image",
            label="Image",
            field_type="media_reference",
            required=True,
        )
        entry = create_content_entry(
            actor=self.editor,
            title="Gallery",
            slug="gallery-entry",
            content_type=document_type,
            organization=self.organization,
            data={"image": media.id},
            content="",
        )

        entry.refresh_from_db()
        self.assertEqual(entry.data["image"], str(media.public_id))
        self.assertTrue(
            MediaUsageReference.objects.filter(
                media=media,
                context=UsageContext.DRAFT,
            ).exists()
        )
        publish(entry.id, actor=self.owner, expected_version=entry.workflow_version)
        self.assertTrue(
            MediaUsageReference.objects.filter(
                media=media,
                context=UsageContext.PUBLISHED,
            ).exists()
        )
        with self.assertRaises(ValidationError):
            media.delete()

        self.client.force_authenticate(user=None)
        delivery = self.client.get(
            f"/api/delivery/media/{media.public_id}/"
            f"?organization={self.organization.id}"
        )
        self.assertEqual(delivery.status_code, status.HTTP_200_OK)
        self.assertEqual(delivery.data["metadata"]["width"], 640)

        entry.refresh_from_db()
        unpublish(entry.id, actor=self.owner, expected_version=entry.workflow_version)
        media.delete()
        self.assertTrue(media.is_deleted)

    def test_nested_block_media_references_are_tracked(self):
        media = self.create_image_media()
        definition = BlockDefinition.objects.create(
            organization=self.organization,
            name="Image",
            key="image-block",
        )
        BlockField.objects.create(
            block_definition=definition,
            key="image",
            label="Image",
            field_type="media_reference",
            required=True,
        )
        document_type = ContentType.objects.create(
            organization=self.organization,
            name="Block gallery",
            slug="block-gallery",
        )
        ContentField.objects.create(
            content_type=document_type,
            key="sections",
            label="Sections",
            field_type="blocks",
            settings={"allowed_blocks": ["image-block"]},
        )
        entry = create_content_entry(
            actor=self.editor,
            title="Blocks",
            slug="block-media",
            content_type=document_type,
            organization=self.organization,
            data={
                "sections": [
                    {
                        "id": "c0a56eb2-3c9a-4ed6-9e28-cc3b00a03ac0",
                        "type": "image-block",
                        "version": 1,
                        "value": {"image": media.id},
                    }
                ]
            },
            content="",
        )

        usage = MediaUsageReference.objects.get(media=media, revision=entry.current_draft_revision)
        self.assertEqual(usage.field_path, "data.sections[0].value.image")

    def test_backoffice_seed_includes_idempotent_media_examples(self):
        call_command(
            "seed_backoffice_examples",
            owner=self.owner.username,
            organization=self.organization.slug,
        )
        counts = (
            Media.objects.filter(organization=self.organization).count(),
            MediaVariant.objects.filter(
                media__organization=self.organization
            ).count(),
            MediaUsageReference.objects.filter(
                organization=self.organization
            ).count(),
        )

        call_command(
            "seed_backoffice_examples",
            owner=self.owner.username,
            organization=self.organization.slug,
        )

        self.assertEqual(counts, (1, 3, 2))
        self.assertEqual(
            counts,
            (
                Media.objects.filter(organization=self.organization).count(),
                MediaVariant.objects.filter(
                    media__organization=self.organization
                ).count(),
                MediaUsageReference.objects.filter(
                    organization=self.organization
                ).count(),
            ),
        )

    def test_unpublished_media_are_not_publicly_deliverable(self):
        media = self.create_image_media()
        process_media_job(media.processing_job.id)

        response = self.client.get(
            f"/api/delivery/media/{media.public_id}/"
            f"?organization={self.organization.id}"
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

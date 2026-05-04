import io
from uuid import NAMESPACE_URL, uuid5

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from PIL import Image

from content.models import (
    BlockDefinition,
    BlockField,
    ContentEntry,
    ContentField,
    ContentType,
)
from content.workflow import create_content_entry, publish, update_draft
from media_library.models import Media, MediaFolder
from media_library.services import create_media, process_media_job
from organizations.models import MembershipRole, Organization, OrganizationMembership


class Command(BaseCommand):
    help = "Create an idempotent block/page example for Django admin."

    def add_arguments(self, parser):
        parser.add_argument("--owner", default="nishu")
        parser.add_argument("--organization", default="cims")

    @transaction.atomic
    def handle(self, *args, **options):
        user_model = get_user_model()
        try:
            owner = user_model.objects.get(username=options["owner"])
        except user_model.DoesNotExist as exc:
            raise CommandError(
                f"Owner user '{options['owner']}' does not exist."
            ) from exc

        organization, _ = Organization.objects.get_or_create(
            slug=options["organization"],
            defaults={
                "name": options["organization"].replace("-", " ").title(),
                "owner": owner,
            },
        )
        OrganizationMembership.objects.update_or_create(
            organization=organization,
            user=owner,
            defaults={"role": MembershipRole.OWNER},
        )
        editor = self._ensure_user(user_model, "demo-editor")
        viewer = self._ensure_user(user_model, "demo-viewer")
        OrganizationMembership.objects.update_or_create(
            organization=organization,
            user=editor,
            defaults={"role": MembershipRole.EDITOR},
        )
        OrganizationMembership.objects.update_or_create(
            organization=organization,
            user=viewer,
            defaults={"role": MembershipRole.VIEWER},
        )

        definitions = {
            key: self._ensure_block(organization, key, name)
            for key, name in (
                ("hero", "Hero"),
                ("rich-text", "Rich text"),
                ("call-to-action", "Call to action"),
                ("column", "Column"),
                ("columns", "Columns"),
            )
        }
        self._ensure_block_field(
            definitions["hero"],
            "heading",
            "Heading",
            "text",
            required=True,
            settings={"min_length": 3, "max_length": 120},
        )
        self._ensure_block_field(
            definitions["hero"],
            "subheading",
            "Subheading",
            "text",
            settings={"max_length": 240},
        )
        self._ensure_block_field(
            definitions["rich-text"],
            "body",
            "Body",
            "text",
            required=True,
        )
        self._ensure_block_field(
            definitions["call-to-action"],
            "label",
            "Label",
            "text",
            required=True,
        )
        self._ensure_block_field(
            definitions["call-to-action"],
            "url",
            "URL",
            "text",
            required=True,
            settings={"pattern": r"^(?:/.*|https?://.*)$"},
        )
        self._ensure_block_field(
            definitions["column"],
            "content",
            "Content",
            "blocks",
            settings={
                "allowed_blocks": ["rich-text", "call-to-action"],
                "max_blocks": 4,
                "max_depth": 4,
            },
        )
        self._ensure_block_field(
            definitions["columns"],
            "items",
            "Columns",
            "blocks",
            required=True,
            settings={
                "allowed_blocks": ["column"],
                "max_blocks": 3,
                "max_depth": 4,
            },
        )

        post_type, _ = ContentType.objects.get_or_create(
            organization=organization,
            slug="post",
            defaults={"name": "Post"},
        )
        self._ensure_content_field(
            post_type,
            "summary",
            "Summary",
            "text",
            settings={"max_length": 280},
        )
        post = ContentEntry.objects.filter(
            organization=organization,
            slug="example-post",
        ).first()
        if post is None:
            post = create_content_entry(
                actor=owner,
                title="Example published post",
                slug="example-post",
                content="Legacy post body retained for compatibility.",
                data=self._entry_data(
                    post_type,
                    {
                        "title": "Example published post",
                        "content": "A complete example body.",
                        "summary": (
                            "A related post used by the landing-page example."
                        ),
                    },
                ),
                content_type=post_type,
                organization=organization,
                change_message="Create the example post",
            )
            publish(post.id, actor=owner, expected_version=post.workflow_version)

        page_type, _ = ContentType.objects.get_or_create(
            organization=organization,
            slug="landing-page",
            defaults={"name": "Landing page", "is_page": True},
        )
        if not page_type.is_page:
            page_type.is_page = True
            page_type.save(update_fields=["is_page"])
        self._ensure_content_field(
            page_type,
            "seo_title",
            "SEO title",
            "text",
            required=True,
            settings={"max_length": 70},
        )
        self._ensure_content_field(
            page_type,
            "featured_post",
            "Featured post",
            "relation",
        )
        self._ensure_content_field(
            page_type,
            "cover_image",
            "Cover image",
            "media_reference",
        )
        self._ensure_content_field(
            page_type,
            "sections",
            "Page sections",
            "blocks",
            required=True,
            settings={
                "allowed_blocks": ["hero", "rich-text", "columns"],
                "max_blocks": 12,
                "max_depth": 4,
            },
        )

        media_folder, _ = MediaFolder.objects.get_or_create(
            organization=organization,
            name="Website examples",
        )
        media = Media.objects.filter(
            organization=organization,
            original_filename="example-cover.png",
        ).first()
        if media is None:
            media = create_media(
                organization=organization,
                uploaded_by=owner,
                upload=self._example_image_upload(),
                folder=media_folder,
                title="Example landing-page cover",
                alt_text="Blue abstract example cover",
            )
            process_media_job(media.processing_job.id)

        page = ContentEntry.objects.filter(
            organization=organization,
            slug="example-landing-page",
        ).first()
        if page is None:
            page = create_content_entry(
                actor=editor,
                title="Example landing page draft",
                slug="example-landing-page",
                content="Legacy fallback for the example landing page.",
                data=self._entry_data(
                    page_type,
                    self._page_data(post.id, media.public_id),
                ),
                content_type=page_type,
                organization=organization,
                change_message="Assemble the first page draft",
            )
            page, _ = update_draft(
                page.id,
                actor=editor,
                expected_version=page.workflow_version,
                title="Example landing page",
                change_message="Editorial title review",
            )
            publish(page.id, actor=owner, expected_version=page.workflow_version)
        elif page.data.get("cover_image") != str(media.public_id):
            updated_data = dict(page.data)
            updated_data["cover_image"] = str(media.public_id)
            page, _ = update_draft(
                page.id,
                actor=editor,
                expected_version=page.workflow_version,
                data=updated_data,
                change_message="Add the media-library cover example",
            )
            publish(page.id, actor=owner, expected_version=page.workflow_version)

        self.stdout.write(
            self.style.SUCCESS(
                "Backoffice examples are ready: "
                f"organization={organization.slug}, page={page.slug}, post={post.slug}."
            )
        )

    def _ensure_user(self, user_model, username):
        user, created = user_model.objects.get_or_create(username=username)
        if created:
            user.set_unusable_password()
            user.save(update_fields=["password"])
        return user

    def _ensure_block(self, organization, key, name):
        definition, _ = BlockDefinition.objects.get_or_create(
            organization=organization,
            key=key,
            version=1,
            defaults={"name": name},
        )
        return definition

    def _ensure_block_field(
        self,
        definition,
        key,
        label,
        field_type,
        *,
        required=False,
        settings=None,
    ):
        field, _ = BlockField.objects.get_or_create(
            block_definition=definition,
            key=key,
            defaults={
                "label": label,
                "field_type": field_type,
                "required": required,
                "settings": settings or {},
            },
        )
        return field

    def _ensure_content_field(
        self,
        content_type,
        key,
        label,
        field_type,
        *,
        required=False,
        settings=None,
    ):
        field, _ = ContentField.objects.get_or_create(
            content_type=content_type,
            key=key,
            defaults={
                "label": label,
                "field_type": field_type,
                "required": required,
                "settings": settings or {},
            },
        )
        return field

    def _entry_data(self, content_type, proposed):
        data = {}
        for field in content_type.fields.all():
            if field.key in proposed:
                data[field.key] = proposed[field.key]
            elif field.has_default:
                data[field.key] = field.default_value
            elif field.required:
                fallbacks = {
                    "text": f"Example {field.label}",
                    "integer": 1,
                    "number": 1,
                    "boolean": True,
                    "json": {},
                    "media_reference": "example-media",
                    "blocks": [],
                }
                if field.field_type not in fallbacks:
                    raise CommandError(
                        f"Cannot seed required field '{field.key}' "
                        f"of type '{field.field_type}'."
                    )
                data[field.key] = fallbacks[field.field_type]
        return data

    def _example_image_upload(self):
        output = io.BytesIO()
        Image.new("RGB", (1200, 630), color=(31, 78, 121)).save(
            output,
            format="PNG",
        )
        return SimpleUploadedFile(
            "example-cover.png",
            output.getvalue(),
            content_type="image/png",
        )

    def _page_data(self, post_id, cover_image_id):
        return {
            "seo_title": "Example composable landing page",
            "featured_post": post_id,
            "cover_image": str(cover_image_id),
            "sections": [
                self._block(
                    "hero",
                    "hero-main",
                    {
                        "heading": "Build pages from reusable blocks",
                        "subheading": "Draft, preview and publish the same structure.",
                    },
                ),
                self._block(
                    "rich-text",
                    "introduction",
                    {
                        "body": (
                            "This section demonstrates a reusable rich-text block."
                        )
                    },
                ),
                self._block(
                    "columns",
                    "feature-columns",
                    {
                        "items": [
                            self._block(
                                "column",
                                "first-column",
                                {
                                    "content": [
                                        self._block(
                                            "rich-text",
                                            "first-column-copy",
                                            {"body": "Schemas and validation"},
                                        )
                                    ]
                                },
                            ),
                            self._block(
                                "column",
                                "second-column",
                                {
                                    "content": [
                                        self._block(
                                            "call-to-action",
                                            "learn-more",
                                            {"label": "Learn more", "url": "/about/"},
                                        )
                                    ]
                                },
                            ),
                        ]
                    },
                ),
            ],
        }

    def _block(self, type_key, stable_name, value):
        return {
            "id": str(uuid5(NAMESPACE_URL, f"cms-example:{stable_name}")),
            "type": type_key,
            "version": 1,
            "value": value,
        }

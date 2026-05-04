import uuid
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from common.models import BaseModel, SoftDeleteQuerySet, TimestampMixin
from organizations.models import Organization


def media_upload_path(instance, filename):
    extension = Path(filename).suffix.lower()
    return f"media/{instance.organization_id}/{instance.public_id}/original{extension}"


def variant_upload_path(instance, filename):
    extension = Path(filename).suffix.lower()
    media = instance.media
    return (
        f"media/{media.organization_id}/{media.public_id}/"
        f"{instance.name}{extension}"
    )


class MediaFolder(BaseModel):
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="media_folders",
    )
    name = models.CharField(max_length=120)
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="children",
    )

    class Meta:
        ordering = ["name", "id"]
        verbose_name = "media folder"
        verbose_name_plural = "media folders"
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "parent", "name"],
                condition=Q(is_deleted=False),
                name="unique_media_folder_name_in_parent",
            ),
            models.UniqueConstraint(
                fields=["organization", "name"],
                condition=Q(parent__isnull=True, is_deleted=False),
                name="unique_root_media_folder_name",
            ),
        ]

    def clean(self):
        super().clean()
        if self.parent_id and self.parent.organization_id != self.organization_id:
            raise ValidationError("Folder parent must belong to the same organization.")
        ancestor = self.parent
        while ancestor is not None:
            if ancestor.pk == self.pk:
                raise ValidationError("Folders cannot contain themselves.")
            ancestor = ancestor.parent

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class MediaKind(models.TextChoices):
    IMAGE = "image", "Image"
    DOCUMENT = "document", "Document"


class ProcessingStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    PROCESSING = "processing", "Processing"
    READY = "ready", "Ready"
    FAILED = "failed", "Failed"


class MediaQuerySet(SoftDeleteQuerySet):
    def delete(self):
        if self.filter(
            usage_references__context="published"
        ).distinct().exists():
            raise ValidationError(
                "Selected media is referenced by published content and cannot "
                "be deleted."
            )
        return super().delete()


class MediaManager(models.Manager.from_queryset(MediaQuerySet)):
    def get_queryset(self):
        return super().get_queryset().filter(is_deleted=False)


class AllMediaManager(models.Manager.from_queryset(MediaQuerySet)):
    pass


class Media(BaseModel):
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="media",
    )
    folder = models.ForeignKey(
        MediaFolder,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="media",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="uploaded_media",
    )
    file = models.FileField(upload_to=media_upload_path, max_length=500)
    original_filename = models.CharField(max_length=255)
    mime_type = models.CharField(max_length=100)
    kind = models.CharField(max_length=20, choices=MediaKind.choices)
    size = models.PositiveBigIntegerField()
    checksum = models.CharField(max_length=64)
    title = models.CharField(max_length=255, blank=True)
    alt_text = models.CharField(max_length=500, blank=True)
    caption = models.TextField(blank=True)
    status = models.CharField(
        max_length=20,
        choices=ProcessingStatus.choices,
        default=ProcessingStatus.PENDING,
    )
    processing_error = models.TextField(blank=True)

    objects = MediaManager()
    all_objects = AllMediaManager()

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = "media"
        verbose_name_plural = "media"
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "checksum"],
                condition=Q(is_deleted=False),
                name="unique_active_media_checksum_per_org",
            )
        ]

    def clean(self):
        super().clean()
        if self.folder_id and self.folder.organization_id != self.organization_id:
            raise ValidationError("Media folder must belong to the same organization.")

    def _validate_not_published(self):
        if self.usage_references.filter(context=UsageContext.PUBLISHED).exists():
            raise ValidationError(
                "This media is referenced by published content and cannot be deleted."
            )

    def delete(self, using=None, keep_parents=False):
        self._validate_not_published()
        return super().delete(using=using, keep_parents=keep_parents)

    def delete_permanently(self, using=None, keep_parents=False):
        self._validate_not_published()
        return super().delete_permanently(
            using=using,
            keep_parents=keep_parents,
        )

    def __str__(self):
        return self.title or self.original_filename


class MediaMetadata(TimestampMixin, models.Model):
    media = models.OneToOneField(
        Media,
        on_delete=models.CASCADE,
        related_name="metadata",
    )
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    format = models.CharField(max_length=20, blank=True)
    color_mode = models.CharField(max_length=20, blank=True)
    page_count = models.PositiveIntegerField(null=True, blank=True)
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = "media metadata"
        verbose_name_plural = "media metadata"

    def __str__(self):
        return f"Metadata for {self.media}"


class MediaVariant(BaseModel):
    media = models.ForeignKey(
        Media,
        on_delete=models.CASCADE,
        related_name="variants",
    )
    name = models.SlugField(max_length=50)
    file = models.FileField(upload_to=variant_upload_path, max_length=500)
    mime_type = models.CharField(max_length=100)
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    size = models.PositiveBigIntegerField()
    checksum = models.CharField(max_length=64)

    class Meta:
        ordering = ["width", "name"]
        verbose_name = "media variant"
        verbose_name_plural = "media variants"
        constraints = [
            models.UniqueConstraint(
                fields=["media", "name"],
                name="unique_media_variant_name",
            )
        ]

    def __str__(self):
        return f"{self.media}: {self.name}"


class UsageContext(models.TextChoices):
    DRAFT = "draft", "Draft"
    PUBLISHED = "published", "Published"


class MediaUsageReference(TimestampMixin, models.Model):
    media = models.ForeignKey(
        Media,
        on_delete=models.CASCADE,
        related_name="usage_references",
    )
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="media_usage_references",
    )
    entry = models.ForeignKey(
        "content.ContentEntry",
        on_delete=models.CASCADE,
        related_name="media_usage_references",
    )
    revision = models.ForeignKey(
        "content.ContentRevision",
        on_delete=models.CASCADE,
        related_name="media_usage_references",
    )
    context = models.CharField(max_length=20, choices=UsageContext.choices)
    field_path = models.CharField(max_length=500)

    class Meta:
        ordering = ["entry_id", "field_path"]
        verbose_name = "media usage reference"
        verbose_name_plural = "media usage references"
        constraints = [
            models.UniqueConstraint(
                fields=["media", "revision", "context", "field_path"],
                name="unique_media_revision_usage_path",
            )
        ]

    def clean(self):
        super().clean()
        organization_ids = {
            self.media.organization_id,
            self.entry.organization_id,
            self.organization_id,
        }
        if len(organization_ids) != 1:
            raise ValidationError("Media usage must remain in one organization.")
        if self.revision.entry_id != self.entry_id:
            raise ValidationError("Usage revision must belong to the entry.")

    def __str__(self):
        return f"{self.media} in {self.entry} ({self.context})"


class MediaProcessingJob(TimestampMixin, models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    media = models.OneToOneField(
        Media,
        on_delete=models.CASCADE,
        related_name="processing_job",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.QUEUED,
    )
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "media processing job"
        verbose_name_plural = "media processing jobs"

    def __str__(self):
        return f"Process {self.media} ({self.status})"

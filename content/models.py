from django.conf import settings
from django.db import models
from django.utils import timezone

from common.models import BaseModel, TimestampMixin
from organizations.models import Organization


class ContentStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    PUBLISHED = "published", "Published"


# Create your models here.
class ContentType(BaseModel):
    name = models.CharField(max_length=100)

    slug = models.SlugField()

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="content_types",
    )

    class Meta:
        unique_together = (
            "organization",
            "slug",
        )

    def __str__(self):
        return self.name


class ContentEntry(BaseModel):
    title = models.CharField(max_length=255)

    slug = models.SlugField()

    content = models.TextField(blank=True)

    status = models.CharField(
        max_length=20,
        choices=ContentStatus.choices,
        default=ContentStatus.DRAFT,
    )

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="entries",
    )

    content_type = models.ForeignKey(
        ContentType,
        on_delete=models.PROTECT,
        related_name="entries",
    )

    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )

    published_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    class Meta:
        # Human-readable names (Admin)
        verbose_name = "Content Entry"
        verbose_name_plural = "Content Entries"

        # Database table (optional if you want an explicit name)
        db_table = "content_entries"

        # Default ordering
        ordering = ["-created_at"]

        # Frequently queried columns
        indexes = [
            models.Index(fields=["status"], name="content_status_idx"),
            models.Index(fields=["slug"], name="content_slug_idx"),
            models.Index(fields=["published_at"], name="content_published_idx"),
            models.Index(
                fields=["organization", "status"],
                name="content_org_status_idx",
            ),
        ]

        # Database constraints
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "slug"],
                name="unique_org_slug",
            )
        ]

        # Used by .latest()
        get_latest_by = "published_at"

        # Database comment (Django 5.2+)
        db_table_comment = "Stores content entries for organizations."
            
        

    def publish(self):
        self.status = ContentStatus.PUBLISHED

        self.published_at = timezone.now()

        self.save(
            update_fields=[
                "status",
                "published_at",
            ]
        )

    def __str__(self):
        return self.title


class AppendOnlyQuerySet(models.QuerySet):
    def delete(self):
        raise TypeError("Audit logs are append-only and cannot be deleted.")

    def update(self, **kwargs):
        raise TypeError("Audit logs are append-only and cannot be updated.")


class AppendOnlyManager(models.Manager.from_queryset(AppendOnlyQuerySet)):
    pass


class AuditLog(TimestampMixin):
    objects = AppendOnlyManager()
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
    )

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
    )

    action = models.CharField(
        max_length=100,
    )

    resource_type = models.CharField(
        max_length=100,
    )

    resource_id = models.PositiveIntegerField()

    metadata = models.JSONField(
        default=dict,
    )

    def delete(self, using=None, keep_parents=False):
        raise TypeError("Audit logs are append-only and cannot be deleted.")

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise TypeError("Audit logs are append-only and cannot be updated.")
        return super().save(*args, **kwargs)

    def __str__(self):
        return (
            f"{self.actor} performed {self.action} on "
            f"{self.resource_type} ({self.resource_id})"
        )

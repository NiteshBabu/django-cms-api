from django.conf import settings
from django.db import models
from django.utils import timezone

from common.models import TimestampMixin
from organizations.models import Organization


class ContentStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    PUBLISHED = "published", "Published"


# Create your models here.
class ContentType(
    TimestampMixin,
    models.Model,
):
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


class ContentEntry(
    TimestampMixin,
    models.Model,
):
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
        ordering = ["-created_at"]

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


class AuditLog(
    TimestampMixin,
    models.Model,
):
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

    def __str__(self):
        return f"{self.actor} performed {self.action} on {self.resource_type} ({self.resource_id})"

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import F

from common.models import BaseModel, TimestampMixin
from organizations.models import Organization


class ContentStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    PUBLISHED = "published", "Published"


class ContentFieldType(models.TextChoices):
    TEXT = "text", "Text"
    INTEGER = "integer", "Integer"
    NUMBER = "number", "Number"
    BOOLEAN = "boolean", "Boolean"
    JSON = "json", "JSON"
    RELATION = "relation", "Relation"
    MEDIA_REFERENCE = "media_reference", "Media reference"
    BLOCKS = "blocks", "Blocks"


class ContentType(BaseModel):
    name = models.CharField(max_length=100)

    slug = models.SlugField()

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="content_types",
    )

    schema_version = models.PositiveIntegerField(default=1, editable=False)

    is_page = models.BooleanField(default=False)

    class Meta:
        unique_together = (
            "organization",
            "slug",
        )

    def __str__(self):
        return self.name


class ContentField(BaseModel):
    content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        related_name="fields",
    )
    key = models.SlugField(max_length=100)
    label = models.CharField(max_length=100)
    field_type = models.CharField(max_length=30, choices=ContentFieldType.choices)
    order = models.PositiveIntegerField(default=0)
    required = models.BooleanField(default=False)
    has_default = models.BooleanField(default=False)
    default_value = models.JSONField(null=True, blank=True)
    settings = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["order", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["content_type", "key"],
                name="unique_content_field_key",
            )
        ]

    def clean(self):
        super().clean()
        from content.blocks import validate_allowed_block_keys
        from content.fields import validate_field_settings
        from content.validation import validate_value, validator_registry

        validate_field_settings(self.field_type, self.settings)
        validate_allowed_block_keys(self)
        for validator_name in self.settings.get("validators", []):
            validator_registry.get(validator_name)
        if not self.has_default and self.default_value is not None:
            raise ValidationError(
                {"default_value": "Set has_default to use a default value."}
            )
        if self.has_default:
            try:
                validate_value(self, self.default_value)
            except ValidationError as exc:
                raise ValidationError({"default_value": exc.messages}) from exc

        has_entries = self.content_type_id and self.content_type.entries.exists()
        if has_entries and self.required and not self.has_default and not self.pk:
            raise ValidationError(
                {
                    "required": (
                        "Existing entries require a default or migration strategy."
                    )
                }
            )

        if self.pk and has_entries and not getattr(self, "_migration_strategy", None):
            previous = type(self).all_objects.get(pk=self.pk)
            if previous.key != self.key or previous.field_type != self.field_type:
                raise ValidationError(
                    "Changing a field key or type requires a migration strategy."
                )

            schema_changed = any(
                (
                    previous.required != self.required,
                    previous.has_default != self.has_default,
                    previous.default_value != self.default_value,
                    previous.settings != self.settings,
                )
            )
            if schema_changed:
                for entry in self.content_type.entries.all():
                    if self.key not in entry.data or entry.data[self.key] is None:
                        if self.required and not self.has_default:
                            raise ValidationError(
                                "This change would invalidate existing entries; "
                                "provide a migration strategy."
                            )
                        continue
                    try:
                        validate_value(self, entry.data[self.key], entry=entry)
                    except ValidationError as exc:
                        raise ValidationError(
                            "This change would invalidate existing entries; "
                            "provide a migration strategy."
                        ) from exc

    @transaction.atomic
    def save(self, *args, migration_strategy=None, **kwargs):
        self._migration_strategy = migration_strategy
        self.full_clean()
        result = super().save(*args, **kwargs)
        ContentType.objects.filter(pk=self.content_type_id).update(
            schema_version=F("schema_version") + 1
        )
        self.content_type.refresh_from_db(fields=["schema_version"])
        return result

    @transaction.atomic
    def delete(self, using=None, keep_parents=False, migration_strategy=None):
        has_values = self.content_type.entries.filter(
            data__has_key=self.key
        ).exists()
        if has_values and not migration_strategy:
            raise ValidationError(
                "Deleting a populated field requires a migration strategy."
            )
        result = super().delete(using=using, keep_parents=keep_parents)
        ContentType.objects.filter(pk=self.content_type_id).update(
            schema_version=F("schema_version") + 1
        )
        self.content_type.refresh_from_db(fields=["schema_version"])
        return result

    def __str__(self):
        return f"{self.content_type}: {self.label}"


class BlockDefinition(BaseModel):
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="block_definitions",
    )
    name = models.CharField(max_length=100)
    key = models.SlugField(max_length=100)
    version = models.PositiveIntegerField(default=1)
    schema_version = models.PositiveIntegerField(default=1, editable=False)

    class Meta:
        ordering = ["name", "version"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "key", "version"],
                name="unique_org_block_key_version",
            )
        ]

    def clean(self):
        super().clean()
        if self.pk and not getattr(self, "_migration_strategy", None):
            from content.blocks import block_definition_is_used

            previous = type(self).all_objects.get(pk=self.pk)
            identity_changed = (
                previous.key != self.key or previous.version != self.version
            )
            if identity_changed and block_definition_is_used(previous):
                raise ValidationError(
                    "Changing a used block key or version requires a migration "
                    "strategy."
                )

    def save(self, *args, migration_strategy=None, **kwargs):
        self._migration_strategy = migration_strategy
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False, migration_strategy=None):
        from content.blocks import block_definition_is_used

        if block_definition_is_used(self) and not migration_strategy:
            raise ValidationError(
                "Deleting a used block version requires a migration strategy."
            )
        return super().delete(using=using, keep_parents=keep_parents)

    def __str__(self):
        return f"{self.name} v{self.version}"


class BlockField(BaseModel):
    block_definition = models.ForeignKey(
        BlockDefinition,
        on_delete=models.CASCADE,
        related_name="fields",
    )
    key = models.SlugField(max_length=100)
    label = models.CharField(max_length=100)
    field_type = models.CharField(max_length=30, choices=ContentFieldType.choices)
    order = models.PositiveIntegerField(default=0)
    required = models.BooleanField(default=False)
    has_default = models.BooleanField(default=False)
    default_value = models.JSONField(null=True, blank=True)
    settings = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["order", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["block_definition", "key"],
                name="unique_block_field_key",
            )
        ]

    def clean(self):
        super().clean()
        from content.blocks import (
            block_definition_is_used,
            validate_allowed_block_keys,
            validate_block_field_schema,
        )
        from content.fields import validate_field_settings
        from content.validation import validate_value, validator_registry

        validate_field_settings(self.field_type, self.settings)
        validate_allowed_block_keys(self)
        for validator_name in self.settings.get("validators", []):
            validator_registry.get(validator_name)
        if not self.has_default and self.default_value is not None:
            raise ValidationError(
                {"default_value": "Set has_default to use a default value."}
            )
        if self.has_default:
            try:
                validate_value(self, self.default_value)
            except ValidationError as exc:
                raise ValidationError({"default_value": exc.messages}) from exc
        validate_block_field_schema(self)

        if self.pk and not getattr(self, "_migration_strategy", None):
            previous = type(self).all_objects.get(pk=self.pk)
            schema_changed = any(
                (
                    previous.key != self.key,
                    previous.field_type != self.field_type,
                    previous.required != self.required,
                    previous.has_default != self.has_default,
                    previous.default_value != self.default_value,
                    previous.settings != self.settings,
                )
            )
            if schema_changed and block_definition_is_used(self.block_definition):
                raise ValidationError(
                    "Changing a used block schema requires a migration strategy."
                )

    @transaction.atomic
    def save(self, *args, migration_strategy=None, **kwargs):
        self._migration_strategy = migration_strategy
        self.full_clean()
        result = super().save(*args, **kwargs)
        BlockDefinition.objects.filter(pk=self.block_definition_id).update(
            schema_version=F("schema_version") + 1
        )
        self.block_definition.refresh_from_db(fields=["schema_version"])
        return result

    @transaction.atomic
    def delete(self, using=None, keep_parents=False, migration_strategy=None):
        from content.blocks import block_definition_is_used

        if block_definition_is_used(self.block_definition) and not migration_strategy:
            raise ValidationError(
                "Deleting a used block field requires a migration strategy."
            )
        result = super().delete(using=using, keep_parents=keep_parents)
        BlockDefinition.objects.filter(pk=self.block_definition_id).update(
            schema_version=F("schema_version") + 1
        )
        self.block_definition.refresh_from_db(fields=["schema_version"])
        return result

    def __str__(self):
        return f"{self.block_definition}: {self.label}"


class ContentEntry(BaseModel):
    title = models.CharField(max_length=255)

    slug = models.SlugField()

    content = models.TextField(blank=True)

    data = models.JSONField(default=dict, blank=True)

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

    current_draft_revision = models.ForeignKey(
        "ContentRevision",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="draft_for_entries",
    )

    published_revision = models.ForeignKey(
        "ContentRevision",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="published_for_entries",
    )

    scheduled_for = models.DateTimeField(null=True, blank=True)

    workflow_version = models.PositiveBigIntegerField(default=0)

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
            
        

    def clean(self):
        super().clean()
        if (
            self.content_type_id
            and self.organization_id
            and self.content_type.organization_id != self.organization_id
        ):
            raise ValidationError(
                {"content_type": "Content type must belong to the organization."}
            )
        if self.content_type_id:
            from content.validation import validate_entry_data

            self.data = validate_entry_data(self.content_type, self.data, entry=self)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.title


class ImmutableRevisionQuerySet(models.QuerySet):
    def delete(self):
        raise TypeError("Content revisions are immutable and cannot be deleted.")

    def update(self, **kwargs):
        raise TypeError("Content revisions are immutable and cannot be updated.")


class ImmutableRevisionManager(
    models.Manager.from_queryset(ImmutableRevisionQuerySet)
):
    pass


class ContentRevision(TimestampMixin):
    objects = ImmutableRevisionManager()

    entry = models.ForeignKey(
        ContentEntry,
        on_delete=models.CASCADE,
        related_name="revisions",
    )
    number = models.PositiveIntegerField()
    title = models.CharField(max_length=255)
    content = models.TextField(blank=True)
    data = models.JSONField(default=dict)
    schema_context = models.JSONField(default=dict)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="content_revisions",
    )
    change_message = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-number"]
        constraints = [
            models.UniqueConstraint(
                fields=["entry", "number"],
                name="unique_entry_revision_number",
            )
        ]

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise TypeError("Content revisions are immutable and cannot be updated.")
        return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        raise TypeError("Content revisions are immutable and cannot be deleted.")

    def __str__(self):
        return f"{self.entry} revision {self.number}"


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

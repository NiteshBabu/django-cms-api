from django.core.exceptions import ValidationError as DjangoValidationError
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from organizations.policies import can_manage_organization
from organizations.serializers import OrganizationSerializer
from organizations.services import can_create_content

from .models import (
    BlockDefinition,
    BlockField,
    ContentEntry,
    ContentField,
    ContentRevision,
    ContentType,
)
from .validation import validate_entry_data
from .workflow import create_content_entry


@extend_schema_field(OpenApiTypes.STR)
class LowerCaseField(serializers.Field):
    def to_representation(self, value):
        return value.lower()


class ContentFieldSerializer(serializers.ModelSerializer):
    class Meta:
        model = ContentField
        fields = [
            "id",
            "key",
            "label",
            "field_type",
            "order",
            "required",
            "has_default",
            "default_value",
            "settings",
        ]
        read_only_fields = ["id"]

    def validate(self, attrs):
        content_type = self.context["content_type"]
        values = {
            "key": self.instance.key if self.instance else None,
            "label": self.instance.label if self.instance else None,
            "field_type": self.instance.field_type if self.instance else None,
            "order": self.instance.order if self.instance else 0,
            "required": self.instance.required if self.instance else False,
            "has_default": self.instance.has_default if self.instance else False,
            "default_value": self.instance.default_value if self.instance else None,
            "settings": self.instance.settings if self.instance else {},
        }
        values.update(attrs)
        candidate = ContentField(content_type=content_type, **values)
        if self.instance:
            candidate.pk = self.instance.pk
            candidate._state.adding = False
            candidate._state.db = self.instance._state.db
            candidate._migration_strategy = self.context.get("migration_strategy")
        try:
            candidate.full_clean(exclude=["content_type"])
        except DjangoValidationError as exc:
            raise serializers.ValidationError(
                getattr(exc, "message_dict", {"non_field_errors": exc.messages})
            ) from exc
        return attrs

    def update(self, instance, validated_data):
        for key, value in validated_data.items():
            setattr(instance, key, value)
        try:
            instance.save(
                migration_strategy=self.context.get("migration_strategy")
            )
        except DjangoValidationError as exc:
            raise serializers.ValidationError(
                getattr(exc, "message_dict", {"non_field_errors": exc.messages})
            ) from exc
        return instance


class ContentTypeSerializer(serializers.ModelSerializer):
    fields = ContentFieldSerializer(many=True, read_only=True)

    class Meta:
        model = ContentType
        fields = [
            "id",
            "name",
            "slug",
            "organization",
            "schema_version",
            "is_page",
            "fields",
            "created_at",
        ]
        read_only_fields = ["id", "schema_version", "fields", "created_at"]

    def validate_organization(self, organization):
        if not can_manage_organization(self.context["request"].user, organization):
            raise serializers.ValidationError("Insufficient permissions.")
        return organization


class BlockFieldSerializer(serializers.ModelSerializer):
    class Meta:
        model = BlockField
        fields = [
            "id",
            "key",
            "label",
            "field_type",
            "order",
            "required",
            "has_default",
            "default_value",
            "settings",
        ]
        read_only_fields = ["id"]

    def validate(self, attrs):
        definition = self.context["block_definition"]
        values = {
            "key": self.instance.key if self.instance else None,
            "label": self.instance.label if self.instance else None,
            "field_type": self.instance.field_type if self.instance else None,
            "order": self.instance.order if self.instance else 0,
            "required": self.instance.required if self.instance else False,
            "has_default": self.instance.has_default if self.instance else False,
            "default_value": self.instance.default_value if self.instance else None,
            "settings": self.instance.settings if self.instance else {},
        }
        values.update(attrs)
        candidate = BlockField(block_definition=definition, **values)
        if self.instance:
            candidate.pk = self.instance.pk
            candidate._state.adding = False
            candidate._state.db = self.instance._state.db
            candidate._migration_strategy = self.context.get("migration_strategy")
        try:
            candidate.full_clean(exclude=["block_definition"])
        except DjangoValidationError as exc:
            raise serializers.ValidationError(
                getattr(exc, "message_dict", {"non_field_errors": exc.messages})
            ) from exc
        return attrs

    def update(self, instance, validated_data):
        for key, value in validated_data.items():
            setattr(instance, key, value)
        try:
            instance.save(
                migration_strategy=self.context.get("migration_strategy")
            )
        except DjangoValidationError as exc:
            raise serializers.ValidationError(
                getattr(exc, "message_dict", {"non_field_errors": exc.messages})
            ) from exc
        return instance


class BlockDefinitionSerializer(serializers.ModelSerializer):
    fields = BlockFieldSerializer(many=True, read_only=True)

    class Meta:
        model = BlockDefinition
        fields = [
            "id",
            "name",
            "key",
            "version",
            "schema_version",
            "organization",
            "fields",
            "created_at",
        ]
        read_only_fields = ["id", "schema_version", "fields", "created_at"]

    def validate_organization(self, organization):
        if not can_manage_organization(self.context["request"].user, organization):
            raise serializers.ValidationError("Insufficient permissions.")
        return organization

    def update(self, instance, validated_data):
        for key, value in validated_data.items():
            setattr(instance, key, value)
        try:
            instance.save(
                migration_strategy=self.context.get("migration_strategy")
            )
        except DjangoValidationError as exc:
            raise serializers.ValidationError(
                getattr(exc, "message_dict", {"non_field_errors": exc.messages})
            ) from exc
        return instance


class ContentRevisionSerializer(serializers.ModelSerializer):
    author_username = serializers.CharField(source="author.username", read_only=True)

    class Meta:
        model = ContentRevision
        fields = [
            "id",
            "number",
            "title",
            "content",
            "data",
            "schema_context",
            "author",
            "author_username",
            "change_message",
            "created_at",
        ]
        read_only_fields = fields


class ContentEntrySerializer(serializers.ModelSerializer):
    organization = OrganizationSerializer(read_only=True)
    org_name = serializers.CharField(source="organization.name")
    org_user = serializers.CharField(source="organization.owner.username")
    slug = LowerCaseField()

    class Meta:
        model = ContentEntry
        fields = [
            "id",
            "title",
            "slug",
            "content",
            "data",
            "status",
            "workflow_version",
            "current_draft_revision",
            "published_revision",
            "scheduled_for",
            "published_at",
            "created_at",
            "organization",
            "content_type",
            "org_name",
            "org_user",
        ]


class DeliveryContentEntrySerializer(serializers.ModelSerializer):
    title = serializers.CharField(source="published_revision.title", read_only=True)
    content = serializers.CharField(
        source="published_revision.content",
        read_only=True,
    )
    data = serializers.SerializerMethodField()

    class Meta:
        model = ContentEntry
        fields = ["id", "title", "slug", "content", "data", "published_at"]

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_data(self, entry):
        data = dict(entry.published_revision.data)
        relation_fields = {
            field["key"]
            for field in entry.published_revision.schema_context.get("fields", [])
            if field.get("type") == "relation"
        }
        cache = self.context.setdefault("relation_cache", {})
        for key in self.context.get("expand", set()) & relation_fields:
            related_id = data.get(key)
            if not isinstance(related_id, int):
                continue
            cache_key = (entry.organization_id, related_id)
            if cache_key not in cache:
                related = ContentEntry.objects.filter(
                    pk=related_id,
                    organization_id=entry.organization_id,
                    content_type__is_deleted=False,
                    status="published",
                    published_revision__isnull=False,
                ).select_related("published_revision").first()
                cache[cache_key] = (
                    {
                        "id": related.id,
                        "slug": related.slug,
                        "title": related.published_revision.title,
                    }
                    if related
                    else None
                )
            data[key] = cache[cache_key]
        return data

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        selected_fields = self.context.get("selected_fields")
        if selected_fields:
            return {
                key: value
                for key, value in representation.items()
                if key in selected_fields
            }
        return representation


class PreviewContentSerializer(serializers.ModelSerializer):
    id = serializers.IntegerField(source="entry.id", read_only=True)
    slug = serializers.CharField(source="entry.slug", read_only=True)

    class Meta:
        model = ContentRevision
        fields = ["id", "title", "slug", "content", "data", "created_at"]


class PreviewTokenResponseSerializer(serializers.Serializer):
    token = serializers.CharField()
    preview_url = serializers.URLField()
    expires_in = serializers.IntegerField()


class ContentEntryCreateSerializer(serializers.ModelSerializer):
    change_message = serializers.CharField(required=False, write_only=True)

    class Meta:
        model = ContentEntry
        fields = [
            "title",
            "slug",
            "content",
            "data",
            "content_type",
            "organization",
            "change_message",
        ]

    def validate_organization(self, organization):
        user = self.context["request"].user
        if not can_create_content(user, organization):
            raise serializers.ValidationError("Insufficient permissions.")
        return organization

    def validate(self, attrs):
        content_type = attrs.get("content_type")
        organization = attrs.get("organization")
        if (
            content_type is not None
            and organization is not None
            and content_type.organization_id != organization.id
        ):
            raise serializers.ValidationError(
                {
                    "content_type": (
                        "Content type must belong to the selected organization."
                    )
                }
            )

        if content_type is not None:
            try:
                attrs["data"] = validate_entry_data(
                    content_type,
                    attrs.get("data", {}),
                )
            except DjangoValidationError as exc:
                raise serializers.ValidationError(
                    {"data": getattr(exc, "message_dict", {"data": exc.messages})}
                ) from exc
        return attrs

    def create(self, validated_data):
        change_message = validated_data.pop("change_message", "Initial draft")
        return create_content_entry(
            actor=self.context["request"].user,
            change_message=change_message,
            **validated_data,
        )


class DraftUpdateSerializer(serializers.Serializer):
    expected_version = serializers.IntegerField(min_value=0, required=False)
    title = serializers.CharField(max_length=255, required=False)
    content = serializers.CharField(required=False, allow_blank=True)
    data = serializers.JSONField(required=False)
    change_message = serializers.CharField(
        max_length=255,
        required=False,
        allow_blank=True,
    )


class WorkflowActionSerializer(serializers.Serializer):
    expected_version = serializers.IntegerField(min_value=0, required=False)


class SchedulePublishSerializer(WorkflowActionSerializer):
    publish_at = serializers.DateTimeField()


class RestoreRevisionSerializer(WorkflowActionSerializer):
    change_message = serializers.CharField(
        max_length=255,
        required=False,
        default="Restored revision",
    )

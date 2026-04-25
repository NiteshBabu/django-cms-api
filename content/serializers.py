from django.core.exceptions import ValidationError as DjangoValidationError
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from organizations.policies import can_manage_organization
from organizations.serializers import OrganizationSerializer
from organizations.services import can_create_content

from .models import ContentEntry, ContentField, ContentRevision, ContentType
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
        candidate = ContentField(content_type=content_type, **attrs)
        try:
            candidate.full_clean(exclude=["content_type"])
        except DjangoValidationError as exc:
            raise serializers.ValidationError(
                getattr(exc, "message_dict", {"non_field_errors": exc.messages})
            ) from exc
        return attrs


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
            "fields",
            "created_at",
        ]
        read_only_fields = ["id", "schema_version", "fields", "created_at"]

    def validate_organization(self, organization):
        if not can_manage_organization(self.context["request"].user, organization):
            raise serializers.ValidationError("Insufficient permissions.")
        return organization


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
            "org_name",
            "org_user",
        ]


class DeliveryContentEntrySerializer(serializers.ModelSerializer):
    title = serializers.CharField(source="published_revision.title", read_only=True)
    content = serializers.CharField(
        source="published_revision.content",
        read_only=True,
    )
    data = serializers.JSONField(source="published_revision.data", read_only=True)

    class Meta:
        model = ContentEntry
        fields = ["id", "title", "slug", "content", "data", "published_at"]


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

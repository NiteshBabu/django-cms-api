from django.core.exceptions import ValidationError as DjangoValidationError
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from organizations.models import Organization
from organizations.policies import can_create_content, can_manage_organization

from .models import (
    Media,
    MediaFolder,
    MediaMetadata,
    MediaUsageReference,
    MediaVariant,
)
from .services import create_media


class MediaFolderSerializer(serializers.ModelSerializer):
    class Meta:
        model = MediaFolder
        fields = ["id", "name", "parent", "organization", "created_at"]
        read_only_fields = ["id", "created_at"]

    def validate_organization(self, organization):
        if not can_manage_organization(self.context["request"].user, organization):
            raise serializers.ValidationError("Insufficient permissions.")
        return organization

    def validate(self, attrs):
        organization = attrs.get(
            "organization", getattr(self.instance, "organization", None)
        )
        parent = attrs.get("parent", getattr(self.instance, "parent", None))
        if parent and parent.organization_id != organization.id:
            raise serializers.ValidationError(
                {"parent": "Folder must belong to the same organization."}
            )
        return attrs


class MediaMetadataSerializer(serializers.ModelSerializer):
    class Meta:
        model = MediaMetadata
        fields = [
            "width",
            "height",
            "format",
            "color_mode",
            "page_count",
            "details",
        ]


class MediaVariantSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()

    class Meta:
        model = MediaVariant
        fields = [
            "name",
            "url",
            "mime_type",
            "width",
            "height",
            "size",
            "checksum",
        ]

    @extend_schema_field(OpenApiTypes.URI)
    def get_url(self, obj):
        request = self.context.get("request")
        return request.build_absolute_uri(obj.file.url) if request else obj.file.url


class MediaUsageSerializer(serializers.ModelSerializer):
    entry_slug = serializers.CharField(source="entry.slug", read_only=True)
    revision_number = serializers.IntegerField(source="revision.number", read_only=True)

    class Meta:
        model = MediaUsageReference
        fields = [
            "context",
            "entry",
            "entry_slug",
            "revision",
            "revision_number",
            "field_path",
        ]


class MediaSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()
    metadata = MediaMetadataSerializer(read_only=True)
    variants = MediaVariantSerializer(many=True, read_only=True)
    usage_references = MediaUsageSerializer(many=True, read_only=True)

    class Meta:
        model = Media
        fields = [
            "id",
            "public_id",
            "organization",
            "folder",
            "original_filename",
            "title",
            "alt_text",
            "caption",
            "mime_type",
            "kind",
            "size",
            "checksum",
            "status",
            "processing_error",
            "url",
            "metadata",
            "variants",
            "usage_references",
            "uploaded_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "public_id",
            "organization",
            "original_filename",
            "mime_type",
            "kind",
            "size",
            "checksum",
            "status",
            "processing_error",
            "url",
            "metadata",
            "variants",
            "usage_references",
            "uploaded_by",
            "created_at",
            "updated_at",
        ]

    @extend_schema_field(OpenApiTypes.URI)
    def get_url(self, obj):
        request = self.context.get("request")
        return request.build_absolute_uri(obj.file.url) if request else obj.file.url


class MediaUploadSerializer(serializers.Serializer):
    organization = serializers.PrimaryKeyRelatedField(
        queryset=Organization.objects.all()
    )
    folder = serializers.PrimaryKeyRelatedField(
        queryset=MediaFolder.objects.all(), required=False, allow_null=True
    )
    file = serializers.FileField()
    title = serializers.CharField(max_length=255, required=False, allow_blank=True)
    alt_text = serializers.CharField(max_length=500, required=False, allow_blank=True)
    caption = serializers.CharField(required=False, allow_blank=True)

    def validate_organization(self, organization):
        if not can_create_content(self.context["request"].user, organization):
            raise serializers.ValidationError("Insufficient permissions.")
        return organization

    def validate(self, attrs):
        folder = attrs.get("folder")
        if folder and folder.organization_id != attrs["organization"].id:
            raise serializers.ValidationError(
                {"folder": "Folder must belong to the same organization."}
            )
        return attrs

    def create(self, validated_data):
        try:
            return create_media(
                uploaded_by=self.context["request"].user,
                upload=validated_data.pop("file"),
                **validated_data,
            )
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc


class DeliveryMediaSerializer(MediaSerializer):
    class Meta(MediaSerializer.Meta):
        fields = [
            "public_id",
            "title",
            "alt_text",
            "caption",
            "mime_type",
            "kind",
            "size",
            "checksum",
            "url",
            "metadata",
            "variants",
        ]

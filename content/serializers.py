from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from organizations.serializers import OrganizationSerializer
from organizations.services import can_create_content

from .models import ContentEntry


@extend_schema_field(OpenApiTypes.STR)
class LowerCaseField(serializers.Field):
    def to_representation(self, value):
        return value.lower()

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
            "status",
            "created_at",
            "organization",
            "org_name",
            "org_user",
        ]


class ContentEntryCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ContentEntry

        fields = [
            "title",
            "slug",
            "content",
            "content_type",
            "organization",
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

        return attrs

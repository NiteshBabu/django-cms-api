from rest_framework import serializers

from organizations.models import OrganizationMembership
from organizations.services import can_create_content

from .models import ContentEntry


class ContentEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = ContentEntry

        fields = [
            "id",
            "title",
            "slug",
            "status",
            "created_at",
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

        def validate_organization(
            self,
            organization,
        ):
            user = self.context["request"].user

            if not can_create_content(user, organization):
                raise serializers.ValidationError("Insufficient permissions.")

            return organization

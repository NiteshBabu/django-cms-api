from django.contrib.auth import get_user_model
from rest_framework import serializers

from organizations.models import MembershipRole, Organization, OrganizationMembership
from organizations.services import create_organization


class OrganizationSerializer(serializers.ModelSerializer):
    owner_username = serializers.CharField(source="owner.username", read_only=True)

    class Meta:
        model = Organization
        fields = ["id", "name", "slug", "owner", "owner_username", "created_at"]
        read_only_fields = ["id", "owner", "owner_username", "created_at"]

    def create(self, validated_data):
        return create_organization(owner=self.context["request"].user, **validated_data)


class MembershipSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source="user.username", read_only=True)

    class Meta:
        model = OrganizationMembership
        fields = ["id", "organization", "user", "username", "role", "created_at"]
        read_only_fields = ["id", "organization", "username", "created_at"]

    def validate_user(self, user):
        if not get_user_model().objects.filter(pk=user.pk).exists():
            raise serializers.ValidationError("Unknown user.")
        return user

    def validate_role(self, role):
        if role == MembershipRole.OWNER:
            raise serializers.ValidationError(
                "Owner role is managed by organization ownership."
            )
        return role

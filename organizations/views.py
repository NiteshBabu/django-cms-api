from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.generics import (
    ListCreateAPIView,
    RetrieveUpdateAPIView,
    RetrieveUpdateDestroyAPIView,
)
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from organizations.models import Organization, OrganizationMembership
from organizations.policies import can_manage_memberships, can_manage_organization
from organizations.serializers import MembershipSerializer, OrganizationSerializer


class OrganizationListCreateView(ListCreateAPIView):
    serializer_class = OrganizationSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Organization.objects.filter(
            memberships__user=self.request.user
        ).distinct()


class OrganizationDetailView(RetrieveUpdateAPIView):
    serializer_class = OrganizationSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Organization.objects.filter(
            memberships__user=self.request.user
        ).distinct()

    def perform_update(self, serializer):
        organization = self.get_object()
        if not can_manage_organization(self.request.user, organization):
            self.permission_denied(self.request, message="Permission denied.")
        serializer.save()


class MembershipListCreateView(ListCreateAPIView):
    serializer_class = MembershipSerializer
    permission_classes = [IsAuthenticated]

    def get_organization(self):
        organization = get_object_or_404(
            Organization,
            pk=self.kwargs["organization_id"],
        )
        if not can_manage_memberships(self.request.user, organization):
            self.permission_denied(self.request, message="Permission denied.")
        return organization

    def get_queryset(self):
        organization = self.get_organization()
        return OrganizationMembership.objects.filter(
            organization=organization
        ).select_related("organization", "user")

    def perform_create(self, serializer):
        serializer.save(organization=self.get_organization())


class MembershipDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = MembershipSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ["patch", "delete", "options"]

    def get_queryset(self):
        organization = get_object_or_404(
            Organization,
            pk=self.kwargs["organization_id"],
        )
        if not can_manage_memberships(self.request.user, organization):
            self.permission_denied(self.request, message="Permission denied.")
        return OrganizationMembership.objects.filter(
            organization=organization
        ).select_related("organization", "user")

    def destroy(self, request, *args, **kwargs):
        membership = self.get_object()
        if membership.user_id == membership.organization.owner_id:
            return Response(
                {
                    "errors": [
                        {
                            "code": "error",
                            "detail": "Owner membership cannot be deleted.",
                            "attr": None,
                        }
                    ]
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        membership.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

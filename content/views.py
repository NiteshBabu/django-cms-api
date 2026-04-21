from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.exceptions import ValidationError
from rest_framework.generics import CreateAPIView, ListAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from content.selectors import entries_visible_to_user
from content.services import log_event
from organizations.services import can_publish_content

from .models import ContentEntry, ContentStatus
from .serializers import ContentEntryCreateSerializer, ContentEntrySerializer


class ContentEntryListView(ListAPIView):
    serializer_class = ContentEntrySerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        return entries_visible_to_user(self.request.user)


class ManagementContentEntryListView(ListAPIView):
    serializer_class = ContentEntrySerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        organization_id = self.request.query_params.get("organization")
        if not organization_id:
            raise ValidationError({"organization": "This query parameter is required."})
        return entries_visible_to_user(
            self.request.user,
            organization_id=organization_id,
        )


class DeliveryContentEntryListView(ListAPIView):
    serializer_class = ContentEntrySerializer

    def get_queryset(self):
        organization_id = self.request.query_params.get("organization")
        if not organization_id:
            raise ValidationError({"organization": "This query parameter is required."})
        return ContentEntry.objects.filter(
            organization_id=organization_id,
            status=ContentStatus.PUBLISHED,
        ).select_related("organization", "content_type", "author")


class ContentEntryCreateListView(CreateAPIView):
    serializer_class = ContentEntryCreateSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return entries_visible_to_user(self.request.user)

    def perform_create(self, serializer):
        serializer.save(author=self.request.user)


class PublishContentView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=None,
        responses={
            200: inline_serializer(
                name="PublishContentResponse",
                fields={"status": serializers.CharField()},
            )
        },
        summary="Publish a content entry",
    )
    def post(self, request, pk):
        entry = get_object_or_404(ContentEntry, pk=pk)

        if not can_publish_content(request.user, entry.organization):
            return Response(
                {"detail": "Permission denied."},
                status=status.HTTP_403_FORBIDDEN,
            )

        entry.publish()
        log_event(
            actor=request.user,
            organization=entry.organization,
            action="content_published",
            resource_type="content_entry",
            resource_id=entry.id,
        )

        return Response({"status": "published"})

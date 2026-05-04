from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import F, Q
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.generics import (
    ListCreateAPIView,
    RetrieveAPIView,
    RetrieveUpdateDestroyAPIView,
)
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from organizations.policies import can_create_content, can_manage_organization

from .models import Media, MediaFolder, UsageContext
from .serializers import (
    DeliveryMediaSerializer,
    MediaFolderSerializer,
    MediaSerializer,
    MediaUploadSerializer,
)
from .services import queue_media_processing


class MediaFolderListCreateView(ListCreateAPIView):
    serializer_class = MediaFolderSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        organization_id = self.request.query_params.get("organization")
        if not organization_id:
            raise ValidationError({"organization": "This parameter is required."})
        return MediaFolder.objects.filter(
            organization_id=organization_id,
            organization__memberships__user=self.request.user,
        ).select_related("parent")


class MediaFolderDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = MediaFolderSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return MediaFolder.objects.filter(
            organization__memberships__user=self.request.user
        ).select_related("organization", "parent")

    def _require_manager(self, folder):
        if not can_manage_organization(self.request.user, folder.organization):
            raise PermissionDenied("Permission denied.")

    def perform_update(self, serializer):
        self._require_manager(self.get_object())
        serializer.save()

    def perform_destroy(self, instance):
        self._require_manager(instance)
        instance.delete()


class MediaListUploadView(ListCreateAPIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get_serializer_class(self):
        if self.request.method == "POST":
            return MediaUploadSerializer
        return MediaSerializer

    def get_queryset(self):
        organization_id = self.request.query_params.get("organization")
        if not organization_id:
            raise ValidationError({"organization": "This parameter is required."})
        queryset = Media.objects.filter(
            organization_id=organization_id,
            organization__memberships__user=self.request.user,
        ).select_related("folder", "uploaded_by", "metadata").prefetch_related(
            "variants", "usage_references__entry", "usage_references__revision"
        )
        if folder := self.request.query_params.get("folder"):
            queryset = queryset.filter(folder_id=folder)
        if kind := self.request.query_params.get("kind"):
            queryset = queryset.filter(kind=kind)
        if processing_status := self.request.query_params.get("status"):
            queryset = queryset.filter(status=processing_status)
        if search := self.request.query_params.get("search"):
            queryset = queryset.filter(
                Q(title__icontains=search)
                | Q(original_filename__icontains=search)
                | Q(alt_text__icontains=search)
            )
        return queryset.distinct()

    @extend_schema(
        request=MediaUploadSerializer,
        responses={status.HTTP_201_CREATED: MediaSerializer},
    )
    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        media = serializer.save()
        output = MediaSerializer(media, context=self.get_serializer_context())
        return Response(output.data, status=status.HTTP_201_CREATED)


class MediaDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = MediaSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return (
            Media.objects.filter(
                organization__memberships__user=self.request.user
            )
            .select_related("organization", "folder", "uploaded_by", "metadata")
            .prefetch_related(
                "variants",
                "usage_references__entry",
                "usage_references__revision",
            )
        )

    def _require_editor(self, media):
        if not can_create_content(self.request.user, media.organization):
            raise PermissionDenied("Permission denied.")

    def perform_update(self, serializer):
        media = self.get_object()
        self._require_editor(media)
        folder = serializer.validated_data.get("folder", media.folder)
        if folder and folder.organization_id != media.organization_id:
            raise ValidationError(
                {"folder": "Folder must belong to the same organization."}
            )
        serializer.save()

    def perform_destroy(self, instance):
        if not can_manage_organization(self.request.user, instance.organization):
            raise PermissionDenied("Permission denied.")
        try:
            instance.delete()
        except DjangoValidationError as exc:
            raise ValidationError(exc.messages) from exc


class MediaProcessView(APIView):
    permission_classes = [IsAuthenticated]
    serializer_class = MediaSerializer

    @extend_schema(responses={status.HTTP_202_ACCEPTED: OpenApiTypes.OBJECT})
    def post(self, request, pk):
        media = get_object_or_404(
            Media.objects.select_related("organization"),
            pk=pk,
            organization__memberships__user=request.user,
        )
        if not can_create_content(request.user, media.organization):
            raise PermissionDenied("Permission denied.")
        job = queue_media_processing(media, force=True)
        return Response(
            {"media": str(media.public_id), "job": job.id, "status": job.status},
            status=status.HTTP_202_ACCEPTED,
        )


class DeliveryMediaDetailView(RetrieveAPIView):
    permission_classes = [AllowAny]
    serializer_class = DeliveryMediaSerializer
    lookup_field = "public_id"

    def get_queryset(self):
        organization_id = self.request.query_params.get("organization")
        if not organization_id:
            raise ValidationError({"organization": "This parameter is required."})
        return Media.objects.filter(
            organization_id=organization_id,
            status="ready",
            usage_references__context=UsageContext.PUBLISHED,
            usage_references__entry__is_deleted=False,
            usage_references__entry__published_revision_id=F(
                "usage_references__revision_id"
            ),
        ).select_related("metadata").prefetch_related("variants").distinct()

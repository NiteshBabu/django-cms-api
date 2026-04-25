from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.generics import (
    CreateAPIView,
    GenericAPIView,
    ListAPIView,
    ListCreateAPIView,
    RetrieveUpdateAPIView,
)
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from content.selectors import entries_visible_to_user
from content.workflow import (
    ConcurrencyError,
    WorkflowError,
    cancel_schedule,
    publish,
    restore_as_draft,
    schedule,
    unpublish,
    update_draft,
)
from organizations.policies import can_manage_organization
from organizations.services import can_create_content, can_publish_content

from .models import ContentEntry, ContentField, ContentStatus, ContentType
from .serializers import (
    ContentEntryCreateSerializer,
    ContentEntrySerializer,
    ContentFieldSerializer,
    ContentRevisionSerializer,
    ContentTypeSerializer,
    DeliveryContentEntrySerializer,
    DraftUpdateSerializer,
    RestoreRevisionSerializer,
    SchedulePublishSerializer,
    WorkflowActionSerializer,
)


class ContentTypeListCreateView(ListCreateAPIView):
    serializer_class = ContentTypeSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        organization_id = self.request.query_params.get("organization")
        if not organization_id:
            raise ValidationError({"organization": "This query parameter is required."})
        return ContentType.objects.filter(
            organization_id=organization_id,
            organization__memberships__user=self.request.user,
        ).prefetch_related("fields")


class ContentTypeDetailView(RetrieveUpdateAPIView):
    serializer_class = ContentTypeSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return ContentType.objects.filter(
            organization__memberships__user=self.request.user
        ).prefetch_related("fields")

    def perform_update(self, serializer):
        content_type = self.get_object()
        if not can_manage_organization(self.request.user, content_type.organization):
            self.permission_denied(self.request, message="Permission denied.")
        serializer.save()


class ContentFieldListCreateView(ListCreateAPIView):
    serializer_class = ContentFieldSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_content_type(self):
        content_type = get_object_or_404(ContentType, pk=self.kwargs["content_type_id"])
        if not can_manage_organization(self.request.user, content_type.organization):
            self.permission_denied(self.request, message="Permission denied.")
        return content_type

    def get_queryset(self):
        return ContentField.objects.filter(content_type=self.get_content_type())

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["content_type"] = self.get_content_type()
        return context

    def perform_create(self, serializer):
        serializer.save(content_type=self.get_content_type())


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
    serializer_class = DeliveryContentEntrySerializer

    def get_queryset(self):
        organization_id = self.request.query_params.get("organization")
        if not organization_id:
            raise ValidationError({"organization": "This query parameter is required."})
        return ContentEntry.objects.filter(
            organization_id=organization_id,
            status=ContentStatus.PUBLISHED,
            published_revision__isnull=False,
        ).select_related("published_revision")


class ContentEntryCreateListView(CreateAPIView):
    serializer_class = ContentEntryCreateSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return entries_visible_to_user(self.request.user)


class EntryWorkflowMixin:
    permission_classes = [IsAuthenticated]

    def get_entry(self):
        return get_object_or_404(
            entries_visible_to_user(self.request.user),
            pk=self.kwargs["pk"],
        )

    def require_edit_permission(self, entry):
        if not can_create_content(self.request.user, entry.organization):
            self.permission_denied(self.request, message="Permission denied.")

    def require_publish_permission(self, entry):
        if not can_publish_content(self.request.user, entry.organization):
            self.permission_denied(self.request, message="Permission denied.")

    def workflow_response(self, operation):
        try:
            entry = operation()
        except ConcurrencyError as exc:
            return Response(
                {"errors": [{"code": "conflict", "detail": str(exc), "attr": None}]},
                status=status.HTTP_409_CONFLICT,
            )
        except WorkflowError as exc:
            return Response(
                {
                    "errors": [
                        {
                            "code": "invalid_transition",
                            "detail": str(exc),
                            "attr": None,
                        }
                    ]
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        if isinstance(entry, tuple):
            entry = entry[0]
        return Response(ContentEntrySerializer(entry).data)


class DraftContentView(EntryWorkflowMixin, GenericAPIView):
    serializer_class = DraftUpdateSerializer

    @extend_schema(responses=ContentEntrySerializer)
    def post(self, request, pk):
        entry = self.get_entry()
        self.require_edit_permission(entry)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self.workflow_response(
            lambda: update_draft(
                entry.id,
                actor=request.user,
                **serializer.validated_data,
            )
        )


class PublishContentView(EntryWorkflowMixin, GenericAPIView):
    serializer_class = WorkflowActionSerializer

    @extend_schema(responses=ContentEntrySerializer)
    def post(self, request, pk):
        entry = self.get_entry()
        self.require_publish_permission(entry)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self.workflow_response(
            lambda: publish(
                entry.id,
                actor=request.user,
                **serializer.validated_data,
            )
        )


class UnpublishContentView(EntryWorkflowMixin, GenericAPIView):
    serializer_class = WorkflowActionSerializer

    @extend_schema(responses=ContentEntrySerializer)
    def post(self, request, pk):
        entry = self.get_entry()
        self.require_publish_permission(entry)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self.workflow_response(
            lambda: unpublish(
                entry.id,
                actor=request.user,
                **serializer.validated_data,
            )
        )


class ScheduleContentView(EntryWorkflowMixin, GenericAPIView):
    serializer_class = SchedulePublishSerializer

    @extend_schema(responses=ContentEntrySerializer)
    def post(self, request, pk):
        entry = self.get_entry()
        self.require_publish_permission(entry)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self.workflow_response(
            lambda: schedule(
                entry.id,
                actor=request.user,
                **serializer.validated_data,
            )
        )


class CancelScheduleContentView(EntryWorkflowMixin, GenericAPIView):
    serializer_class = WorkflowActionSerializer

    @extend_schema(responses=ContentEntrySerializer)
    def post(self, request, pk):
        entry = self.get_entry()
        self.require_publish_permission(entry)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self.workflow_response(
            lambda: cancel_schedule(
                entry.id,
                actor=request.user,
                **serializer.validated_data,
            )
        )


class ContentRevisionListView(EntryWorkflowMixin, ListAPIView):
    serializer_class = ContentRevisionSerializer

    def get_queryset(self):
        return self.get_entry().revisions.select_related("author")


class RestoreRevisionView(EntryWorkflowMixin, GenericAPIView):
    serializer_class = RestoreRevisionSerializer

    @extend_schema(responses=ContentEntrySerializer)
    def post(self, request, pk, revision_id):
        entry = self.get_entry()
        self.require_edit_permission(entry)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self.workflow_response(
            lambda: restore_as_draft(
                entry.id,
                revision_id,
                actor=request.user,
                **serializer.validated_data,
            )
        )

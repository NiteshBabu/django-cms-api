from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError as DjangoValidationError
from django.shortcuts import get_object_or_404
from django.urls import reverse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.generics import (
    CreateAPIView,
    GenericAPIView,
    ListAPIView,
    ListCreateAPIView,
    RetrieveAPIView,
    RetrieveDestroyAPIView,
    RetrieveUpdateDestroyAPIView,
)
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from content.delivery import (
    apply_delivery_filters,
    parse_delivery_options,
    revision_etag,
)
from content.previews import create_preview_token, decode_preview_token
from content.selectors import entries_visible_to_user
from content.services import log_event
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

from .models import (
    BlockDefinition,
    BlockField,
    ContentEntry,
    ContentField,
    ContentRevision,
    ContentStatus,
    ContentType,
)
from .serializers import (
    BlockDefinitionSerializer,
    BlockFieldSerializer,
    ContentEntryCreateSerializer,
    ContentEntrySerializer,
    ContentFieldSerializer,
    ContentRevisionSerializer,
    ContentTypeSerializer,
    DeliveryContentEntrySerializer,
    DraftUpdateSerializer,
    PreviewContentSerializer,
    PreviewTokenResponseSerializer,
    RestoreRevisionSerializer,
    SchedulePublishSerializer,
    WorkflowActionSerializer,
)

DELIVERY_PARAMETERS = [
    OpenApiParameter(
        "organization",
        OpenApiTypes.INT,
        OpenApiParameter.QUERY,
        required=True,
        description="Organization ID.",
    ),
    OpenApiParameter(
        "slug",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        description="Filter by exact slug.",
    ),
    OpenApiParameter(
        "content_type",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        description="Filter by Document Type slug.",
    ),
    OpenApiParameter(
        "ordering",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        description="One of published_at, title, slug, with optional leading minus.",
    ),
    OpenApiParameter(
        "fields",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        description="Bounded comma-separated response fields.",
    ),
    OpenApiParameter(
        "expand",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        description="Bounded comma-separated relation field keys; one level only.",
    ),
]


class BlockDefinitionListCreateView(ListCreateAPIView):
    serializer_class = BlockDefinitionSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        organization_id = self.request.query_params.get("organization")
        if not organization_id:
            raise ValidationError({"organization": "This query parameter is required."})
        return BlockDefinition.objects.filter(
            organization_id=organization_id,
            organization__memberships__user=self.request.user,
        ).prefetch_related("fields")


class BlockDefinitionDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = BlockDefinitionSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return BlockDefinition.objects.filter(
            organization__memberships__user=self.request.user
        ).prefetch_related("fields")

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["migration_strategy"] = self.request.query_params.get(
            "migration_strategy"
        )
        return context

    def require_management_permission(self, definition):
        if not can_manage_organization(self.request.user, definition.organization):
            self.permission_denied(self.request, message="Permission denied.")

    def perform_update(self, serializer):
        self.require_management_permission(self.get_object())
        serializer.save()

    def perform_destroy(self, instance):
        self.require_management_permission(instance)
        try:
            instance.delete(
                migration_strategy=self.request.query_params.get(
                    "migration_strategy"
                )
            )
        except DjangoValidationError as exc:
            raise ValidationError(exc.messages) from exc


class BlockFieldListCreateView(ListCreateAPIView):
    serializer_class = BlockFieldSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_definition(self):
        definition = get_object_or_404(
            BlockDefinition,
            pk=self.kwargs["block_definition_id"],
        )
        if not can_manage_organization(self.request.user, definition.organization):
            self.permission_denied(self.request, message="Permission denied.")
        return definition

    def get_queryset(self):
        return BlockField.objects.filter(block_definition=self.get_definition())

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if not getattr(self, "swagger_fake_view", False):
            context["block_definition"] = self.get_definition()
        return context

    def perform_create(self, serializer):
        serializer.save(block_definition=self.get_definition())


class BlockFieldDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = BlockFieldSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return BlockField.objects.filter(
            block_definition_id=self.kwargs["block_definition_id"],
            block_definition__organization__memberships__user=self.request.user,
        ).select_related("block_definition__organization")

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if getattr(self, "swagger_fake_view", False):
            return context
        field = self.get_object()
        if not can_manage_organization(
            self.request.user,
            field.block_definition.organization,
        ):
            self.permission_denied(self.request, message="Permission denied.")
        context["block_definition"] = field.block_definition
        context["migration_strategy"] = self.request.query_params.get(
            "migration_strategy"
        )
        return context

    def perform_destroy(self, instance):
        if not can_manage_organization(
            self.request.user,
            instance.block_definition.organization,
        ):
            self.permission_denied(self.request, message="Permission denied.")
        try:
            instance.delete(
                migration_strategy=self.request.query_params.get(
                    "migration_strategy"
                )
            )
        except DjangoValidationError as exc:
            raise ValidationError(exc.messages) from exc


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


class ContentTypeDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = ContentTypeSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return ContentType.objects.filter(
            organization__memberships__user=self.request.user
        ).prefetch_related("fields")

    def require_management_permission(self, content_type):
        if not can_manage_organization(self.request.user, content_type.organization):
            self.permission_denied(self.request, message="Permission denied.")

    def perform_update(self, serializer):
        self.require_management_permission(self.get_object())
        serializer.save()

    def perform_destroy(self, instance):
        self.require_management_permission(instance)
        instance.delete()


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


class ContentFieldDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = ContentFieldSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return ContentField.objects.filter(
            content_type_id=self.kwargs["content_type_id"],
            content_type__organization__memberships__user=self.request.user,
        ).select_related("content_type__organization")

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if getattr(self, "swagger_fake_view", False):
            return context
        field = self.get_object()
        if not can_manage_organization(
            self.request.user,
            field.content_type.organization,
        ):
            self.permission_denied(self.request, message="Permission denied.")
        context["content_type"] = field.content_type
        context["migration_strategy"] = self.request.query_params.get(
            "migration_strategy"
        )
        return context

    def perform_destroy(self, instance):
        if not can_manage_organization(
            self.request.user,
            instance.content_type.organization,
        ):
            self.permission_denied(self.request, message="Permission denied.")
        migration_strategy = self.request.query_params.get("migration_strategy")
        if not migration_strategy:
            raise ValidationError(
                {"migration_strategy": "This query parameter is required."}
            )
        try:
            instance.delete(migration_strategy=migration_strategy)
        except DjangoValidationError as exc:
            raise ValidationError(exc.messages) from exc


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


class DeliveryQueryMixin:
    serializer_class = DeliveryContentEntrySerializer

    def get_delivery_options(self):
        if not hasattr(self, "_delivery_options"):
            self._delivery_options = parse_delivery_options(self.request.query_params)
        return self._delivery_options

    def get_queryset(self):
        organization_id = self.request.query_params.get("organization")
        if not organization_id:
            raise ValidationError({"organization": "This query parameter is required."})
        options = self.get_delivery_options()
        queryset = ContentEntry.objects.filter(
            organization_id=organization_id,
            content_type__is_deleted=False,
            status=ContentStatus.PUBLISHED,
            published_revision__isnull=False,
        ).select_related("published_revision")
        queryset = apply_delivery_filters(queryset, self.request.query_params)
        return queryset.order_by(options["ordering"], "id")

    def get_serializer_context(self):
        context = super().get_serializer_context()
        options = self.get_delivery_options()
        context.update(options)
        return context

    def revision_identities(self, entries):
        identities = []
        related_ids = set()
        expand = self.get_delivery_options()["expand"]
        for entry in entries:
            identities.append(
                f"{entry.published_revision_id}:"
                f"{entry.published_at.isoformat() if entry.published_at else ''}"
            )
            relation_fields = {
                field["key"]
                for field in entry.published_revision.schema_context.get("fields", [])
                if field.get("type") == "relation"
            }
            for key in expand & relation_fields:
                related_id = entry.published_revision.data.get(key)
                if isinstance(related_id, int):
                    related_ids.add(related_id)

        related_entries = ContentEntry.objects.filter(
            pk__in=related_ids,
            organization_id=self.request.query_params.get("organization"),
            content_type__is_deleted=False,
            status=ContentStatus.PUBLISHED,
            published_revision__isnull=False,
        ).values_list("published_revision_id", "published_at")
        identities.extend(
            f"{revision_id}:{published_at.isoformat() if published_at else ''}"
            for revision_id, published_at in related_entries
        )
        return sorted(identities)

    def conditional_response(self, revision_ids, response_factory):
        etag = revision_etag(revision_ids, self.request.query_params)
        if self.request.headers.get("If-None-Match") == etag:
            response = Response(status=status.HTTP_304_NOT_MODIFIED)
        else:
            response = response_factory()
        response["ETag"] = etag
        response["Cache-Control"] = "public, max-age=60"
        return response


class DeliveryContentEntryListView(DeliveryQueryMixin, ListAPIView):
    @extend_schema(
        parameters=DELIVERY_PARAMETERS,
        examples=[
            OpenApiExample(
                "Published entry",
                value={
                    "count": 1,
                    "results": [
                        {
                            "id": 1,
                            "slug": "welcome",
                            "title": "Welcome",
                            "data": {"body": "Hello"},
                        }
                    ],
                },
                response_only=True,
            )
        ]
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        entries = list(page if page is not None else queryset)
        revision_ids = self.revision_identities(entries)

        def response_factory():
            serializer = self.get_serializer(entries, many=True)
            if page is not None:
                return self.get_paginated_response(serializer.data)
            return Response(serializer.data)

        return self.conditional_response(revision_ids, response_factory)


class DeliveryContentEntryDetailView(DeliveryQueryMixin, RetrieveAPIView):
    lookup_field = "slug"

    @extend_schema(parameters=DELIVERY_PARAMETERS)
    def retrieve(self, request, *args, **kwargs):
        entry = self.get_object()
        return self.conditional_response(
            self.revision_identities([entry]),
            lambda: Response(self.get_serializer(entry).data),
        )


class ContentEntryCreateListView(CreateAPIView):
    serializer_class = ContentEntryCreateSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return entries_visible_to_user(self.request.user)


class ContentEntryDetailView(RetrieveDestroyAPIView):
    serializer_class = ContentEntrySerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return entries_visible_to_user(self.request.user)

    def perform_destroy(self, instance):
        if not can_create_content(self.request.user, instance.organization):
            self.permission_denied(self.request, message="Permission denied.")
        instance.delete()
        log_event(
            actor=self.request.user,
            organization=instance.organization,
            action="content_deleted",
            resource_type="content_entry",
            resource_id=instance.id,
        )


class ContentRevisionDetailView(RetrieveAPIView):
    serializer_class = ContentRevisionSerializer
    permission_classes = [IsAuthenticated]
    lookup_url_kwarg = "revision_id"

    def get_queryset(self):
        return ContentRevision.objects.filter(
            entry_id=self.kwargs["pk"],
            entry__organization__memberships__user=self.request.user,
        ).select_related("author", "entry")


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


class PreviewTokenView(EntryWorkflowMixin, GenericAPIView):
    serializer_class = WorkflowActionSerializer

    @extend_schema(
        request=None,
        responses=PreviewTokenResponseSerializer,
        summary="Create a short-lived preview token",
    )
    def post(self, request, pk):
        entry = self.get_entry()
        self.require_edit_permission(entry)
        if entry.current_draft_revision_id is None:
            raise ValidationError({"entry": "Entry has no draft revision."})
        token = create_preview_token(entry, entry.current_draft_revision)
        path = reverse("preview-content", kwargs={"token": token})
        payload = {
            "token": token,
            "preview_url": request.build_absolute_uri(path),
            "expires_in": settings.PREVIEW_TOKEN_MAX_AGE,
        }
        return Response(PreviewTokenResponseSerializer(payload).data)


class PreviewContentView(RetrieveAPIView):
    serializer_class = PreviewContentSerializer
    authentication_classes = []
    permission_classes = []

    def get_object(self):
        try:
            payload = decode_preview_token(self.kwargs["token"])
        except (signing.BadSignature, signing.SignatureExpired) as exc:
            raise NotFound("Preview token is invalid or expired.") from exc
        return get_object_or_404(
            ContentRevision.objects.select_related("entry"),
            pk=payload.get("revision_id"),
            entry_id=payload.get("entry_id"),
            entry__organization_id=payload.get("organization_id"),
            entry__is_deleted=False,
            entry__content_type__is_deleted=False,
        )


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

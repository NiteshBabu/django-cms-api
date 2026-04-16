from rest_framework import status
from rest_framework.generics import CreateAPIView, ListAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from content.services import log_event
from organizations.models import OrganizationMembership
from organizations.services import can_publish_content

from .models import ContentEntry
from .serializers import ContentEntryCreateSerializer, ContentEntrySerializer

# Create your views here.


class ContentEntryListView(ListAPIView):

    serializer_class = ContentEntrySerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        organization_ids = OrganizationMembership.objects.filter(
            user=self.request.user
        ).values_list(
            "organization_id",
            flat=True,
        )

        return ContentEntry.objects.filter(
            organization_id__in=organization_ids
        ).select_related(
            "organization",
            "content_type",
            "author",
        )


class ContentEntryCreateListView(CreateAPIView):

    serializer_class = ContentEntryCreateSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        organization_ids = OrganizationMembership.objects.filter(
            user=self.request.user
        ).values_list(
            "organization_id",
            flat=True,
        )

        return ContentEntry.objects.filter(
            organization_id__in=organization_ids
        ).select_related(
            "organization",
            "content_type",
            "author",
        )


class PublishContentView(APIView):
    permission_classes = [IsAuthenticated]

    def post(
        self,
        request,
        pk,
    ):
        entry = ContentEntry.objects.get(pk=pk)

        if not can_publish_content(
            request.user,
            entry.organization,
        ):
            return Response(
                {"detail": "Permission denied."},
                status=status.HTTP_403_FORBIDDEN,
            )

        entry.publish()
        # for audit logging, we can log the event of publishing content
        log_event(
            actor=request.user,
            organization=entry.organization,
            action="content_published",
            resource_type="content_entry",
            resource_id=entry.id,
        )
        
        return Response({"status": "published"})

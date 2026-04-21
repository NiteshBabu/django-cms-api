from django.urls import path

from organizations.views import (
    MembershipDetailView,
    MembershipListCreateView,
    OrganizationDetailView,
    OrganizationListCreateView,
)

urlpatterns = [
    path(
        "organizations/",
        OrganizationListCreateView.as_view(),
        name="organization-list",
    ),
    path(
        "organizations/<int:pk>/",
        OrganizationDetailView.as_view(),
        name="organization-detail",
    ),
    path(
        "organizations/<int:organization_id>/memberships/",
        MembershipListCreateView.as_view(),
        name="membership-list",
    ),
    path(
        "organizations/<int:organization_id>/memberships/<int:pk>/",
        MembershipDetailView.as_view(),
        name="membership-detail",
    ),
]

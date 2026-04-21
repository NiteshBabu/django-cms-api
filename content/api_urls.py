from django.urls import path

from content.views import (
    ContentEntryCreateListView,
    DeliveryContentEntryListView,
    ManagementContentEntryListView,
    PublishContentView,
)

urlpatterns = [
    path(
        "delivery/entries/",
        DeliveryContentEntryListView.as_view(),
        name="delivery-entry-list",
    ),
    path(
        "management/entries/",
        ManagementContentEntryListView.as_view(),
        name="management-entry-list",
    ),
    path(
        "management/entries/create/",
        ContentEntryCreateListView.as_view(),
        name="management-entry-create",
    ),
    path(
        "management/entries/<int:pk>/publish/",
        PublishContentView.as_view(),
        name="management-entry-publish",
    ),
]

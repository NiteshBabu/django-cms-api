from django.urls import path

from .views import (ContentEntryCreateListView, ContentEntryListView,
                    PublishContentView)

urlpatterns = [
    path(
        "entries/",
        ContentEntryListView.as_view(),
    ),
    path(
        "entries/create/",
        ContentEntryCreateListView.as_view(),
    ),
    path(
        "entries/<int:pk>/publish/",
        PublishContentView.as_view(),
    ),
]

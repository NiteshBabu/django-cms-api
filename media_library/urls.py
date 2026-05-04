from django.urls import path

from .views import (
    DeliveryMediaDetailView,
    MediaDetailView,
    MediaFolderDetailView,
    MediaFolderListCreateView,
    MediaListUploadView,
    MediaProcessView,
)

urlpatterns = [
    path("management/media/folders/", MediaFolderListCreateView.as_view()),
    path(
        "management/media/folders/<int:pk>/",
        MediaFolderDetailView.as_view(),
    ),
    path("management/media/", MediaListUploadView.as_view()),
    path("management/media/<int:pk>/", MediaDetailView.as_view()),
    path("management/media/<int:pk>/process/", MediaProcessView.as_view()),
    path(
        "delivery/media/<uuid:public_id>/",
        DeliveryMediaDetailView.as_view(),
    ),
]

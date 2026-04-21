"""
URL configuration for app project.
"""

from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("core.urls")),
    path("api/auth/", include("users.urls")),
    path("api/content/", include("content.urls")),
    path("api/", include("content.api_urls")),
    path("api/management/", include("organizations.urls")),
]

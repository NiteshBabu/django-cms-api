from django.urls import path

from core.openapi import OpenAPISchemaView

from .views import HealthCheckView

urlpatterns = [
    path("health/", HealthCheckView.as_view()),
    path("schema/", OpenAPISchemaView.as_view(), name="openapi-schema"),
]

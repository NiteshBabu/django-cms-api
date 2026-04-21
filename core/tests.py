from rest_framework import status
from rest_framework.test import APITestCase


class APIDocumentationTests(APITestCase):
    def test_generated_schema_is_public(self):
        response = self.client.get("/api/schema/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["openapi"], "3.0.3")
        self.assertEqual(response.data["info"]["title"], "CMS API")

    def test_swagger_ui_is_available(self):
        response = self.client.get("/api/docs/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertContains(response, "/api/schema/")

    def test_redoc_is_available(self):
        response = self.client.get("/api/redoc/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertContains(response, "/api/schema/")


class HealthCheckAPITests(APITestCase):
    def test_health_check_is_public(self):
        response = self.client.get("/api/health/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.json(),
            {
                "status": "ok",
                "service": "headless-cms",
            },
        )

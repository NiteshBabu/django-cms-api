from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase


class JWTAuthenticationAPITests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.password = "a-secure-test-password"
        cls.user = get_user_model().objects.create_user(
            username="api-user",
            email="api-user@example.com",
            password=cls.password,
        )

    def test_user_can_obtain_and_refresh_tokens(self):
        token_response = self.client.post(
            "/api/auth/token/",
            {
                "username": self.user.username,
                "password": self.password,
            },
            format="json",
        )

        self.assertEqual(token_response.status_code, status.HTTP_200_OK)
        self.assertIn("access", token_response.data)
        self.assertIn("refresh", token_response.data)

        refresh_response = self.client.post(
            "/api/auth/token/refresh/",
            {"refresh": token_response.data["refresh"]},
            format="json",
        )

        self.assertEqual(refresh_response.status_code, status.HTTP_200_OK)
        self.assertIn("access", refresh_response.data)

    def test_invalid_credentials_are_rejected(self):
        response = self.client.post(
            "/api/auth/token/",
            {
                "username": self.user.username,
                "password": "wrong-password",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

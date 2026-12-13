from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from .models import UserProfile


class GoogleLoginViewTests(TestCase):

    def setUp(self):
        self.client = APIClient()
        self.url = "/api/google-login/"

    def _post(self, role=None, token_info=None):
        data = {"id_token": "google-id-token"}
        if role is not None:
            data["role"] = role

        with patch(
            "accounts.views.google_id_token.verify_oauth2_token",
            return_value=token_info or {
                "email": "Farmer@Example.com",
                "email_verified": True,
                "name": "Google Farmer",
            },
        ):
            return self.client.post(self.url, data, format="json")

    def test_new_user_without_valid_role_is_asked_for_role(self):
        response = self._post(role="seller")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"needs_role": True})
        self.assertFalse(User.objects.filter(email="farmer@example.com").exists())

    def test_new_user_is_created_from_verified_google_token(self):
        response = self._post(role="farmer")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["message"], "Login successful")
        user = User.objects.get(email="farmer@example.com")
        self.assertEqual(user.username, "farmer")
        self.assertEqual(user.first_name, "Google Farmer")
        self.assertFalse(user.has_usable_password())
        self.assertEqual(user.profile.role, "farmer")
        self.assertTrue(user.profile.is_email_verified)
        self.assertIn("access", response.json()["tokens"])
        self.assertIn("refresh", response.json()["tokens"])

    def test_existing_inactive_user_uses_login_suspension_error(self):
        user = User.objects.create_user(
            username="buyer",
            email="farmer@example.com",
            password="password",
            is_active=False,
        )
        UserProfile.objects.create(user=user, role="buyer")

        response = self._post(role="farmer")

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["account_suspended"], True)
        self.assertEqual(user.profile.role, "buyer")

    def test_unverified_google_email_is_rejected(self):
        response = self._post(
            role="farmer",
            token_info={
                "email": "farmer@example.com",
                "email_verified": False,
            },
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            response.json(),
            {"error": "Google account email is not verified"},
        )

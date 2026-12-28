from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import override_settings
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from .models import UserProfile


@override_settings(PRIMARY_ADMIN_EMAIL="admin@example.com")
class SessionTests(APITestCase):
    def account(self, role="farmer"):
        user = User.objects.create_user(
            username=role,
            email=f"{role}@example.com",
            password="test-password",
            is_staff=role == "admin",
        )
        UserProfile.objects.create(user=user, role=role, is_email_verified=True)
        return user

    def login(self, user):
        response = self.client.post(
            "/api/login/",
            {"email": user.email, "password": "test-password"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        return response.data["tokens"]

    def session(self, access):
        return self.client.get(
            "/api/session/", HTTP_AUTHORIZATION=f"Bearer {access}"
        )

    def refresh(self, refresh):
        return self.client.post("/api/token/refresh/", {"refresh": refresh}, format="json")

    def test_current_session_requires_auth_and_returns_actual_user_for_each_role(self):
        self.assertEqual(self.client.get("/api/session/").status_code, 401)
        for role in ("farmer", "buyer", "admin"):
            with self.subTest(role=role):
                user = self.account(role)
                response = self.session(self.login(user)["access"])
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response.data["id"], user.id)
                self.assertEqual(response.data["role"], role)
                self.assertIs(response.data["can_access_admin"], role == "admin")

    def test_expired_access_refreshes_and_logout_revokes_refresh(self):
        user = self.account()
        tokens = self.login(user)
        expired = AccessToken(tokens["access"])
        expired.set_exp(lifetime=timedelta(seconds=-1))
        self.assertEqual(self.session(str(expired)).status_code, 401)
        refreshed = self.refresh(tokens["refresh"])
        self.assertEqual(refreshed.status_code, 200, refreshed.data)
        self.assertEqual(set(refreshed.data), {"access"})
        self.assertEqual(self.session(refreshed.data["access"]).status_code, 200)
        logout = self.client.post(
            "/api/logout/", {"refresh": tokens["refresh"]}, format="json"
        )
        self.assertEqual(logout.status_code, 200, logout.data)
        self.assertEqual(self.refresh(tokens["refresh"]).status_code, 401)

    def test_google_login_method_survives_refresh_for_an_existing_password_user(self):
        user = self.account("buyer")
        self.assertFalse(self.session(self.login(user)["access"]).data["google_login"])
        with patch(
            "accounts.views.google_id_token.verify_oauth2_token",
            return_value={"email": user.email, "email_verified": True},
        ):
            login = self.client.post("/api/google-login/", {"id_token": "test"}, format="json")
        self.assertEqual(login.status_code, 200, login.data)
        refreshed = self.refresh(login.data["tokens"]["refresh"])
        self.assertEqual(refreshed.status_code, 200, refreshed.data)
        self.assertTrue(self.session(refreshed.data["access"]).data["google_login"])

    def test_invalid_expired_suspended_and_deleted_refresh_tokens_are_rejected(self):
        user = self.account()
        valid = self.login(user)["refresh"]
        expired = RefreshToken(valid)
        expired.set_exp(lifetime=timedelta(seconds=-1))
        for invalid in ("invalid", str(expired)):
            self.assertEqual(self.refresh(invalid).status_code, 401)
        user.is_active = False
        user.save()
        self.assertEqual(self.refresh(valid).status_code, 401)
        user.delete()
        self.assertEqual(self.refresh(valid).status_code, 401)

    def assert_session_denied(self, tokens):
        session = self.session(tokens["access"])
        self.assertEqual(session.status_code, 403)
        self.assertNotIn("role", session.data)
        refreshed = self.refresh(tokens["refresh"])
        self.assertEqual(refreshed.status_code, 401)
        self.assertNotIn("access", refreshed.data)

    def test_admin_session_rechecks_primary_email_on_restore_and_refresh(self):
        tokens = self.login(self.account("admin"))
        with self.settings(PRIMARY_ADMIN_EMAIL="different@example.com"):
            self.assert_session_denied(tokens)

    def test_unverified_session_cannot_be_restored_or_refreshed(self):
        user = self.account("buyer")
        tokens = self.login(user)
        user.profile.is_email_verified = False
        user.profile.save(update_fields=["is_email_verified"])
        self.assert_session_denied(tokens)

    def test_missing_profile_prevents_restore_and_refresh(self):
        user = self.account()
        tokens = self.login(user)
        user.profile.delete()
        self.assert_session_denied(tokens)

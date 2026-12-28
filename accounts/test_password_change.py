from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connections
from rest_framework.test import APITestCase, APITransactionTestCase, APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from .models import UserProfile


URL = "/api/change-password/"
OLD = "Original-4$secret"
NEW = "Replacement-7$secret"


class PasswordChangeTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username="farmer", email="farmer@example.com", password=OLD)
        UserProfile.objects.create(user=self.user, role="farmer", is_email_verified=True)
        self.refresh = str(RefreshToken.for_user(self.user))
        self.access = str(RefreshToken(self.refresh).access_token)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access}")

    def change(self, **values):
        return self.client.post(URL, {"current_password": OLD, "new_password": NEW, **values}, format="json")

    def test_success_persists_and_revokes_refresh_tokens_without_echoing_passwords(self):
        self.user.profile.reset_otp = "pending-reset-hash"
        self.user.profile.is_reset_otp_verified = True
        self.user.profile.save()
        second = str(RefreshToken.for_user(self.user))
        response = self.change()
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(NEW, str(response.data))
        self.assertNotIn(OLD, str(response.data))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW))
        self.assertIsNone(self.user.profile.reset_otp)
        self.assertFalse(self.user.profile.is_reset_otp_verified)
        for token in (self.refresh, second):
            self.assertEqual(self.client.post("/api/token/refresh/", {"refresh": token}).status_code, 401)
        # Current JWT design permits issued access tokens until their short expiry.
        self.assertEqual(self.client.get("/api/session/").status_code, 200)
        self.assertEqual(self.change().status_code, 400)
        self.client.credentials()
        for password, expected in ((OLD, 401), (NEW, 200)):
            self.assertEqual(self.client.post("/api/login/", {
                "email": self.user.email, "password": password,
            }).status_code, expected)

    def test_wrong_current_invalid_input_and_django_validation_preserve_credentials(self):
        before = self.user.password
        cases = [
            {"current_password": "wrong"},
            {"new_password": ""},
            {"new_password": "12345678"},
            {"new_password": OLD},
            {"new_password": "abc"},
        ]
        for values in cases:
            self.assertEqual(self.change(**values).status_code, 400)
        self.user.refresh_from_db()
        self.assertEqual(self.user.password, before)
        self.assertEqual(self.client.post("/api/token/refresh/", {"refresh": self.refresh}).status_code, 200)

    def test_password_spaces_are_preserved_and_can_be_used_to_log_in(self):
        password = " " + NEW + " "
        self.assertEqual(self.change(new_password=password).status_code, 200)
        self.client.credentials()
        response = self.client.post("/api/login/", {
            "email": self.user.email, "password": password,
        })
        self.assertEqual(response.status_code, 200)

    def test_requires_active_verified_farmer_and_existing_password(self):
        self.client.credentials()
        self.assertEqual(self.change().status_code, 401)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access}")
        for role in ("buyer", "admin"):
            self.user.profile.role = role
            self.user.profile.save()
            self.assertEqual(self.change().status_code, 403)
        self.user.profile.role = "farmer"
        self.user.profile.is_email_verified = False
        self.user.profile.save()
        self.assertEqual(self.change().status_code, 403)
        self.user.profile.is_email_verified = True
        self.user.profile.save()
        self.user.set_unusable_password()
        self.user.save()
        self.assertEqual(self.change().status_code, 400)
        self.user.is_active = False
        self.user.save()
        self.assertEqual(self.change().status_code, 401)

    def test_repeated_invalid_attempts_are_throttled(self):
        for _ in range(5):
            self.assertEqual(self.change(current_password="wrong").status_code, 400)
        self.assertEqual(self.change().status_code, 429)

    def test_missing_fields_and_user_similar_password_are_rejected(self):
        self.assertEqual(self.client.post(URL, {"new_password": NEW}).status_code, 400)
        self.assertEqual(self.change(new_password="farmer@example.com").status_code, 400)

    def test_failure_to_revoke_rolls_back_password_and_reset_challenge(self):
        self.user.profile.reset_otp = "hashed-challenge"
        self.user.profile.save()
        with patch("accounts.password_change.BlacklistedToken.objects.bulk_create",
                   side_effect=RuntimeError("failure")), self.assertRaises(RuntimeError):
            self.change()
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(OLD))
        self.assertEqual(self.user.profile.reset_otp, "hashed-challenge")


class PasswordChangeRaceTests(APITransactionTestCase):
    def test_concurrent_changes_use_current_password_once(self):
        cache.clear()
        user = User.objects.create_user(username="farmer", password=OLD)
        UserProfile.objects.create(user=user, role="farmer", is_email_verified=True)
        token = str(RefreshToken.for_user(user).access_token)
        barrier = Barrier(2, timeout=10)

        def change(index):
            try:
                client = APIClient()
                client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
                barrier.wait()
                return client.post(URL, {"current_password": OLD, "new_password": NEW + str(index)}).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(change, (0, 1))), [200, 400])
        user.refresh_from_db()
        self.assertTrue(user.check_password(NEW + "0") or user.check_password(NEW + "1"))

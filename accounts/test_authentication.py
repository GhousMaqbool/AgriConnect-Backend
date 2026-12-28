from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import connections
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase, APITransactionTestCase

from .models import LoginRateLimit, UserProfile


@override_settings(PRIMARY_ADMIN_EMAIL="primary@example.com")
class AuthContractTests(APITestCase):
    def setUp(self):
        self.send = self.enterContext(patch("accounts.views.send_otp_email"))
        self.payload = {
            "username": "New Farmer", "email": "new@example.com", "role": "farmer",
            "password": "  strong-harvest-79!  ", "password2": "  strong-harvest-79!  ",
        }

    def test_required_fields_and_invalid_email_do_not_create_accounts(self):
        missing = self.client.post("/api/register/", {}, format="json")
        self.assertEqual(missing.status_code, 400)
        self.assertEqual(set(missing.data), {"username", "email", "password", "password2", "role"})
        invalid = self.client.post("/api/register/", {**self.payload, "email": "invalid"})
        self.assertEqual(invalid.status_code, 400)
        self.assertIn("email", invalid.data)
        self.assertFalse(User.objects.exists())
        self.send.assert_not_called()

    def test_configured_password_rules_and_confirmation(self):
        for password in ("1234567", "password", "123456789", "new@example.com"):
            response = self.client.post("/api/register/", {
                **self.payload, "password": password, "password2": password,
            })
            self.assertEqual(response.status_code, 400)
            self.assertIn("password", response.data)
        mismatch = self.client.post("/api/register/", {**self.payload, "password2": "different"})
        self.assertEqual(mismatch.status_code, 400)
        self.assertIn("password", mismatch.data)
        self.assertFalse(User.objects.exists())
        self.send.assert_not_called()

    def test_optional_fields_whitespace_password_and_otp_then_login(self):
        with patch("accounts.verification.secrets.randbelow", return_value=12345):
            response = self.client.post("/api/register/", self.payload, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.data["requires_email_verification"])
        self.assertNotIn("tokens", response.data)
        user = User.objects.get(email=self.payload["email"])
        self.assertTrue(user.check_password(self.payload["password"]))
        self.assertFalse(user.check_password(self.payload["password"].strip()))
        credentials = {key: self.payload[key] for key in ("email", "password")}
        self.assertEqual(self.client.post("/api/login/", credentials).status_code, 403)
        verified = self.client.post("/api/verify-email-otp/", {
            "email": self.payload["email"], "otp": "012345",
        })
        self.assertEqual(verified.status_code, 200)
        login = self.client.post("/api/login/", credentials)
        self.assertEqual(login.status_code, 200)
        self.assertEqual(set(login.data["tokens"]), {"access", "refresh"})


@override_settings(AUTH_LOGIN_THROTTLE_RATES={"account": (2, 60), "ip": (5, 60)})
class LoginThrottleTests(APITestCase):
    def login(self, email="missing@example.com", ip="192.0.2.1", **headers):
        return self.client.post("/api/login/", {
            "email": email, "password": "invalid",
        }, format="json", REMOTE_ADDR=ip, **headers)

    def test_account_limit_across_ips_case_variants_and_recovery(self):
        self.assertEqual(self.login().status_code, 401)
        self.assertEqual(self.login("MISSING@example.com", "192.0.2.2").status_code, 401)
        blocked = self.login(ip="192.0.2.3")
        self.assertEqual(blocked.status_code, 429)
        self.assertTrue(0 < int(blocked["Retry-After"]) <= 60)
        self.assertEqual(self.login("other@example.com").status_code, 401)
        LoginRateLimit.objects.update(window_start=timezone.now() - timedelta(seconds=61))
        self.assertEqual(self.login().status_code, 401)

    def test_ip_limit_and_untrusted_forwarding_cannot_bypass_it(self):
        for index in range(5):
            self.assertEqual(self.login(f"user{index}@example.com",
                HTTP_X_FORWARDED_FOR=f"198.51.100.{index}").status_code, 401)
        self.assertEqual(self.login("next@example.com",
            HTTP_X_FORWARDED_FOR="198.51.100.99").status_code, 429)

    @override_settings(AUTH_TRUSTED_PROXY_HOPS=1)
    def test_verified_proxy_clients_have_separate_budgets(self):
        for index in range(5):
            self.assertEqual(self.login(f"user{index}@example.com",
                HTTP_X_FORWARDED_FOR="spoofed, 198.51.100.1").status_code, 401)
        self.assertEqual(self.login("next@example.com",
            HTTP_X_FORWARDED_FOR="changed, 198.51.100.1").status_code, 429)
        self.assertEqual(self.login("next@example.com",
            HTTP_X_FORWARDED_FOR="spoofed, 198.51.100.2").status_code, 401)

    def test_google_is_protected_before_calling_provider(self):
        with patch("accounts.views.google_id_token.verify_oauth2_token", side_effect=ValueError) as google:
            for _ in range(5):
                self.assertEqual(self.client.post("/api/google-login/", {"id_token": "test"}).status_code, 401)
            self.assertEqual(self.client.post("/api/google-login/", {"id_token": "test"}).status_code, 429)
            self.assertEqual(google.call_count, 5)


@override_settings(AUTH_LOGIN_THROTTLE_RATES={"account": (2, 60), "ip": (100, 60)})
class ConcurrentLoginThrottleTests(APITransactionTestCase):
    def test_parallel_attempts_share_atomic_account_budget(self):
        barrier = Barrier(4, timeout=15)

        def login(index):
            try:
                barrier.wait()
                return APIClient().post("/api/login/", {
                    "email": "missing@example.com", "password": "invalid",
                }, REMOTE_ADDR=f"192.0.2.{index}").status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sorted(pool.map(login, range(4))), [401, 401, 429, 429])

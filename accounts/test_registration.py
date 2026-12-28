from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import connections
from django.test import override_settings, skipUnlessDBFeature
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase, APITransactionTestCase

from .models import UserProfile


SIGNUP = {
    "email": "New@Example.com",
    "username": "New Farmer",
    "role": "farmer",
    "password": "sample-password",
    "password2": "sample-password",
    "phone": "12345",
}
EMAIL = "new@example.com"
REGISTER = "/api/register/"
RESEND = "/api/resend-email-otp/"
VERIFY = "/api/verify-email-otp/"


@override_settings(PRIMARY_ADMIN_EMAIL="primary@example.com")
class RegistrationTests(APITestCase):
    def setUp(self):
        self.send = self.enterContext(patch("accounts.views.send_otp_email"))
        self.random = self.enterContext(
            patch("accounts.verification.secrets.randbelow", return_value=12345)
        )

    def register(self, **changes):
        return self.client.post(REGISTER, {**SIGNUP, **changes}, format="json")

    def verify(self, code="012345"):
        return self.client.post(VERIFY, {"email": EMAIL.upper(), "otp": code})

    def test_signup_is_inactive_until_single_use_verification_then_login(self):
        response = self.register()
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.data["requires_email_verification"])
        self.assertTrue(response.data["verification_email_sent"])
        self.assertNotIn("tokens", response.data)
        self.assertNotIn("012345", str(response.data))
        self.assertEqual(self.send.call_args.kwargs["recipient_email"], EMAIL)
        self.assertIn("012345", self.send.call_args.kwargs["message"])
        user = User.objects.get(email=EMAIL)
        self.assertFalse(user.is_active)
        self.assertFalse(user.profile.is_email_verified)
        self.assertNotEqual(user.profile.email_otp, "012345")
        self.assertNotIn(user.profile.email_otp, str(response.data))
        credentials = {"email": EMAIL, "password": SIGNUP["password"]}
        login = self.client.post("/api/login/", credentials)
        self.assertEqual(login.status_code, 403)
        self.assertTrue(login.data["requires_email_verification"])
        self.assertNotIn("tokens", login.data)
        with patch("accounts.views.google_id_token.verify_oauth2_token",
                   return_value={"email": EMAIL, "email_verified": True}):
            google = self.client.post("/api/google-login/", {"id_token": "test"})
        self.assertEqual(google.status_code, 403)
        self.assertNotIn("tokens", google.data)
        self.assertEqual(self.verify("999999").status_code, 400)
        self.assertEqual(self.verify().status_code, 200)
        self.assertEqual(self.verify().status_code, 400)
        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertTrue(user.profile.is_email_verified)
        self.assertIsNone(user.profile.email_otp)
        self.assertIsNone(user.profile.email_otp_expiry)
        self.assertIn("tokens", self.client.post("/api/login/", credentials).data)

    def test_expiry_resend_attempts_and_password_reset_are_independent(self):
        self.register(role="buyer")
        profile = UserProfile.objects.get()
        profile.email_otp_expiry = timezone.now() - timedelta(seconds=1)
        profile.save(update_fields=["email_otp_expiry"])
        self.assertEqual(self.verify().status_code, 400)
        self.random.return_value = 654321
        self.assertEqual(self.client.post(RESEND, {"email": EMAIL}).status_code, 200)
        self.assertEqual(self.verify().status_code, 400)
        for _ in range(3):
            self.assertEqual(self.verify("999999").status_code, 400)
        self.assertEqual(self.verify("654321").status_code, 429)
        self.assertEqual(self.client.post(RESEND, {"email": EMAIL}).status_code, 429)
        self.assertEqual(self.client.post("/api/forgot-password/", {"email": EMAIL}).status_code, 200)
        self.assertEqual(self.send.call_count, 2)
        self.assertFalse(User.objects.get().is_active)

    def test_resend_replaces_previous_code_and_limits_sends(self):
        self.register()
        self.random.side_effect = [678901, 543210]
        for _ in range(2):
            result = self.client.post(RESEND, {"email": EMAIL.upper()})
            self.assertEqual(result.status_code, 200)
            self.assertNotIn("otp", result.data)
        self.assertEqual(self.client.post(RESEND, {"email": EMAIL}).status_code, 429)
        self.assertEqual(self.send.call_count, 3)
        self.assertEqual(self.verify("678901").status_code, 400)
        self.assertEqual(self.verify("543210").status_code, 200)

    def test_duplicate_registration_cannot_replace_pending_credentials(self):
        self.register()
        response = self.register(email=EMAIL, role="buyer", password="changed", password2="changed")
        self.assertEqual(response.status_code, 400)
        user = User.objects.get()
        self.assertTrue(user.check_password(SIGNUP["password"]))
        self.assertEqual(user.profile.role, "farmer")
        self.assertFalse(user.is_active)
        self.send.assert_called_once()

    def test_suspended_verified_legacy_and_privileged_accounts_are_protected(self):
        unknown = self.client.post(RESEND, {"email": "unknown@example.com"})
        for name, active, verified, role in (
            ("suspended", False, True, "buyer"),
            ("existing", True, True, "farmer"),
            ("legacy", False, False, "buyer"),
            ("admin", False, False, "admin"),
        ):
            email = f"{name}@example.com"
            user = User.objects.create_user(username=name, email=email, is_active=active)
            UserProfile.objects.create(user=user, role=role, is_email_verified=verified)
            self.assertEqual(self.register(email=email).status_code, 400)
            self.assertEqual(self.client.post(RESEND, {"email": email}).data, unknown.data)
            self.assertEqual(self.client.post(VERIFY, {"email": email, "otp": "012345"}).status_code, 400)
            user.refresh_from_db()
            self.assertEqual(user.is_active, active)
            self.assertFalse(user.has_usable_password())
            self.assertEqual(user.profile.role, role)
        self.assertEqual(self.register(email="PRIMARY@example.com").status_code, 400)
        self.assertEqual(self.register(role="admin").status_code, 400)
        self.send.assert_not_called()

    def test_legacy_unverified_account_cannot_login_or_resume_signup(self):
        user = User.objects.create_user(
            username="legacy", email=EMAIL, password=SIGNUP["password"],
        )
        UserProfile.objects.create(user=user, role="farmer", is_email_verified=False)
        password = self.client.post(
            "/api/login/", {"email": EMAIL, "password": SIGNUP["password"]},
        )
        with patch("accounts.views.google_id_token.verify_oauth2_token",
                   return_value={"email": EMAIL, "email_verified": True}):
            google = self.client.post("/api/google-login/", {"id_token": "test"})
        for result in (password, google):
            self.assertEqual(result.status_code, 403)
            self.assertNotIn("tokens", result.data)
            self.assertNotIn("requires_email_verification", result.data)
            self.assertIn("support", result.data["error"])
        self.client.post(RESEND, {"email": EMAIL})
        self.send.assert_not_called()

    def test_delivery_failure_is_safe_and_resend_recovers(self):
        self.send.side_effect = RuntimeError("Brevo 012345")
        with self.assertLogs("accounts.views", level="ERROR") as logs:
            result = self.register()
        self.assertFalse(result.data["verification_email_sent"])
        self.assertNotIn("012345", str(logs.output) + str(result.data))
        self.assertFalse(User.objects.get().is_active)
        self.send.side_effect = None
        self.random.return_value = 854321
        self.assertEqual(self.client.post(RESEND, {"email": EMAIL}).status_code, 200)
        self.assertEqual(self.verify("854321").status_code, 200)


@skipUnlessDBFeature("has_select_for_update")
class RegistrationRaceTests(APITransactionTestCase):
    def race(self, url, payload):
        barrier = Barrier(2, timeout=10)

        def post(index):
            try:
                barrier.wait()
                return APIClient().post(
                    url, payload, format="json", REMOTE_ADDR=f"192.0.2.{index}",
                ).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            return sorted(executor.map(post, (1, 2)))

    def test_simultaneous_signup_and_single_use(self):
        with patch("accounts.views.send_otp_email") as send, patch(
            "accounts.verification.secrets.randbelow", return_value=123456,
        ):
            self.assertEqual(self.race(REGISTER, SIGNUP), [201, 400])
        send.assert_called_once()
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(self.race(VERIFY, {"email": EMAIL, "otp": "123456"}), [200, 400])
        self.assertTrue(User.objects.get().is_active)

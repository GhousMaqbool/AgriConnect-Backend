from datetime import timedelta
from unittest.mock import Mock, patch

import requests
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from .models import UserProfile
from .views import RESET_GENERIC_MESSAGE, deliver_password_reset_code


@override_settings(BREVO_API_KEY="test-api-key", DEFAULT_FROM_EMAIL="sender@example.com")
class PasswordResetDeliveryTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.email = "recipient@example.com"
        self.user = User.objects.create_user(
            username="recipient", email=self.email, password="original-password",
        )
        self.profile = UserProfile.objects.create(
            user=self.user, role="farmer", is_email_verified=True,
        )

    def request(self, email=None):
        return self.client.post("/api/forgot-password/", {"email": email or self.email})

    def response(self):
        response = Mock()
        response.content = b"response-present"
        response.json.return_value = {"messageId": "provider-reference"}
        return response

    def test_reset_uses_signup_transport_and_config_then_verifies(self):
        with patch("accounts.views.requests.post", return_value=self.response()) as post, self.assertLogs("accounts.views", level="INFO") as logs:
            response = self.request(" Recipient@Example.com ")
        self.assertEqual(response.status_code, 200)
        args = post.call_args
        self.assertEqual(args.args[0], "https://api.brevo.com/v3/smtp/email")
        self.assertEqual(args.kwargs["headers"]["api-key"], "test-api-key")
        self.assertEqual(args.kwargs["json"]["sender"]["email"], "sender@example.com")
        self.assertEqual(args.kwargs["json"]["to"], [{"email": self.email}])
        self.assertEqual(args.kwargs["json"]["subject"], "AgriConnect Password Reset OTP")
        code = args.kwargs["json"]["textContent"].split("OTP is ")[1].split(".")[0]
        self.profile.refresh_from_db()
        self.assertNotEqual(self.profile.reset_otp, code)
        self.assertEqual(len(self.profile.reset_otp), 64)
        self.assertTrue(timezone.now() + timedelta(minutes=9) < self.profile.reset_otp_expiry <= timezone.now() + timedelta(minutes=10))
        self.assertEqual(self.client.post("/api/verify-reset-otp/", {"email": self.email, "otp": code}).status_code, 200)
        self.assertIn("accepted by provider", " ".join(logs.output))
        for secret in (code, self.email, "test-api-key", "provider-reference"):
            self.assertNotIn(secret, " ".join(logs.output) + str(response.data))

    def test_failure_unknown_and_inactive_keep_identical_public_contract(self):
        provider_response = requests.Response()
        provider_response.status_code = 401
        sensitive = f"{self.email} test-api-key secret-code"
        error = requests.HTTPError(sensitive, response=provider_response)
        with patch("accounts.views.requests.post", side_effect=error), self.assertLogs("accounts.views", level="ERROR") as logs:
            failed = self.request()
        self.assertIn("reason=provider_rejected status=401", " ".join(logs.output))
        self.assertNotIn(sensitive, " ".join(logs.output))
        for secret in (self.email, "test-api-key", "secret-code"):
            self.assertNotIn(secret, " ".join(logs.output))
        with patch("accounts.views.requests.post") as post:
            unknown = self.request("missing@example.com")
            self.user.is_active = False
            self.user.save(update_fields=["is_active"])
            inactive = self.request()
            post.assert_not_called()
        for result in (failed, unknown, inactive):
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.data, {"message": RESET_GENERIC_MESSAGE})

    def test_provider_response_without_message_id_is_not_accepted(self):
        for result in ({}, {"message": "Email sent successfully"}, {"messageId": ""}, {"messageId": " "}, None):
            with self.subTest(result=result), patch("accounts.views.send_otp_email", return_value=result), self.assertLogs("accounts.views", level="ERROR"):
                self.assertFalse(deliver_password_reset_code(self.email, "test-code"))

    def test_transport_failures_are_sanitized(self):
        for error, reason in ((requests.Timeout("secret-code"), "timeout"), (requests.ConnectionError("test-api-key"), "connection"), (ValueError(self.email), "unexpected_response")):
            with self.subTest(reason=reason), patch("accounts.views.send_otp_email", side_effect=error), self.assertLogs("accounts.views", level="ERROR") as logs:
                self.assertFalse(deliver_password_reset_code(self.email, "test-code"))
            self.assertIn("reason=" + reason, " ".join(logs.output))
            for value in (self.email, "secret-code", "test-api-key"):
                self.assertNotIn(value, " ".join(logs.output))

    def test_missing_configuration_makes_no_network_call(self):
        with override_settings(BREVO_API_KEY=""), patch("accounts.views.requests.post") as post, self.assertLogs("accounts.views", level="ERROR") as logs:
            self.assertFalse(deliver_password_reset_code(self.email, "test-code"))
        post.assert_not_called()
        self.assertIn("missing_configuration", " ".join(logs.output))

    def test_invalid_input_does_not_call_provider(self):
        with patch("accounts.views.requests.post") as post:
            self.assertEqual(self.request("not-an-email").status_code, 400)
        post.assert_not_called()

    def test_failed_send_consumes_budget_and_resend_replaces_code(self):
        with patch("accounts.views.secrets.randbelow", side_effect=[111111, 222222, 333333]):
            with patch("accounts.views.requests.post", side_effect=requests.Timeout()), self.assertLogs("accounts.views", level="ERROR"):
                self.assertEqual(self.request().status_code, 200)
            with patch("accounts.views.requests.post", return_value=self.response()):
                self.assertEqual(self.request().status_code, 200)
                self.assertEqual(self.client.post("/api/verify-reset-otp/", {"email": self.email, "otp": "111111"}).status_code, 400)
                self.assertEqual(self.client.post("/api/verify-reset-otp/", {"email": self.email, "otp": "222222"}).status_code, 200)
                self.assertEqual(self.request().status_code, 200)
                self.assertEqual(self.request().status_code, 429)

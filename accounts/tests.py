from unittest.mock import patch
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone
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


@override_settings(PRIMARY_ADMIN_EMAIL=" Primary@Example.com ")
class AdminLoginPolicyTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def make_user(self, email, role, is_staff=False, is_active=True):
        user = User.objects.create_user(
            username=email,
            email=email,
            password="test-password",
            is_staff=is_staff,
            is_active=is_active,
        )
        UserProfile.objects.create(user=user, role=role, is_email_verified=True)
        return user

    def google_login(self, email):
        with patch(
            "accounts.views.google_id_token.verify_oauth2_token",
            return_value={"email": email, "email_verified": True},
        ):
            return self.client.post(
                "/api/google-login/", {"id_token": "verified-token"}, format="json"
            )

    def password_login(self, email):
        return self.client.post(
            "/api/login/", {"email": email, "password": "test-password"}, format="json"
        )

    def test_primary_admin_can_login_by_both_methods(self):
        self.make_user("primary@example.com", "admin", is_staff=True)
        for login in (self.google_login, self.password_login):
            with self.subTest(method=login.__name__):
                response = login("primary@example.com")
                self.assertEqual(response.status_code, 200)
                self.assertIs(response.data["user"]["can_access_admin"], True)
                self.assertIn("access", response.data["tokens"])

    def test_other_admin_and_staff_are_denied_by_both_methods(self):
        for email, role, staff in (
            ("admin@example.com", "admin", True),
            ("role@example.com", "admin", False),
            ("staff@example.com", "farmer", True),
        ):
            self.make_user(email, role, is_staff=staff)
            for login in (self.google_login, self.password_login):
                with self.subTest(email=email, method=login.__name__):
                    response = login(email)
                    self.assertEqual(response.status_code, 403)
                    self.assertTrue(response.data["admin_access_denied"])
                    self.assertNotIn("tokens", response.data)

    def test_misconfigured_primary_is_denied_by_both_methods(self):
        self.make_user("primary@example.com", "farmer")
        for login in (self.google_login, self.password_login):
            with self.subTest(method=login.__name__):
                response = login("primary@example.com")
                self.assertEqual(response.status_code, 403)
                self.assertTrue(response.data["admin_configuration_error"])
                self.assertNotIn("tokens", response.data)

    def test_normal_farmer_and_buyer_google_login(self):
        for role in ("farmer", "buyer"):
            email = f"{role}@example.com"
            self.make_user(email, role)
            with self.subTest(role=role):
                response = self.google_login(email)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data["user"]["role"], role)
                self.assertIs(response.data["user"]["can_access_admin"], False)
                self.assertIn("access", response.data["tokens"])

    def test_inactive_google_user_cannot_login(self):
        self.make_user("inactive@example.com", "buyer", is_active=False)
        response = self.google_login("inactive@example.com")
        self.assertEqual(response.status_code, 403)
        self.assertTrue(response.data["account_suspended"])
        self.assertNotIn("tokens", response.data)

    def test_invalid_google_token_cannot_login(self):
        with patch(
            "accounts.views.google_id_token.verify_oauth2_token",
            side_effect=ValueError("invalid token"),
        ):
            response = self.client.post(
                "/api/google-login/", {"id_token": "invalid"}, format="json"
            )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data, {"error": "Invalid Google ID token"})


class PasswordResetSecurityTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.email = 'reset@example.com'
        self.user = User.objects.create_user(
            username='reset', email=self.email, password='old-password',
        )
        self.profile = UserProfile.objects.create(
            user=self.user, role='farmer', is_email_verified=True,
        )

    def request_code(self, email=None):
        with patch('accounts.views.send_mail', return_value=1) as send, patch(
            'accounts.views.secrets.randbelow', return_value=123456,
        ), self.captureOnCommitCallbacks(execute=True):
            response = self.client.post('/api/forgot-password/', {
                'email': email or self.email,
            }, format='json')
        return response, send

    def verify(self, otp='123456', email=None):
        response = self.client.post('/api/verify-reset-otp/', {
            'email': email or self.email, 'otp': otp,
        }, format='json')
        if response.status_code == 200:
            self.reset_token = response.data['reset_token']
        return response

    def reset(self, otp='123456'):
        return self.client.post('/api/reset-password/', {
            'email': self.email, 'reset_token': getattr(self, 'reset_token', 'invalid'), 'new_password': 'new-password',
        }, format='json')

    def test_successful_reset_login_and_reuse(self):
        response, send = self.request_code()
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('123456', str(response.data))
        self.assertIn('123456', send.call_args.kwargs['message'])
        self.profile.refresh_from_db()
        self.assertNotEqual(self.profile.reset_otp, '123456')
        self.assertEqual(len(self.profile.reset_otp), 64)
        self.assertEqual(self.verify().status_code, 200)
        self.assertEqual(self.reset().status_code, 200)
        self.assertEqual(self.reset().status_code, 400)
        response = self.client.post('/api/login/', {
            'email': self.email, 'password': 'new-password',
        }, format='json')
        self.assertEqual(response.status_code, 200)

    def test_incorrect_and_expired_codes_are_rejected(self):
        self.request_code()
        self.assertEqual(self.verify('654321').status_code, 400)
        self.profile.refresh_from_db()
        self.profile.reset_otp_expiry = timezone.now() - timedelta(seconds=1)
        self.profile.save(update_fields=['reset_otp_expiry'])
        self.assertEqual(self.verify().status_code, 400)
        self.assertEqual(self.reset().status_code, 400)

    def test_five_failures_invalidate_the_challenge(self):
        self.request_code()
        for _ in range(5):
            self.assertEqual(self.verify('999999').status_code, 400)
        self.profile.refresh_from_db()
        self.assertIsNone(self.profile.reset_otp)
        self.assertEqual(self.verify().status_code, 400)

    def test_cooldown_for_known_and_unknown_email(self):
        for email in (self.email, 'missing@example.com'):
            self.assertEqual(self.request_code(email)[0].status_code, 200)
            self.assertEqual(self.request_code(email)[0].status_code, 429)

    def test_unknown_and_known_responses_are_generic(self):
        known, _ = self.request_code()
        unknown, send = self.request_code('missing@example.com')
        self.assertEqual(known.status_code, unknown.status_code)
        self.assertEqual(known.data, unknown.data)
        self.assertNotIn('otp', known.data)
        send.assert_not_called()
        self.assertEqual(self.verify('999999').data,
                         self.verify('999999', 'missing@example.com').data)

    def test_delivery_failure_does_not_reveal_account_or_log_otp(self):
        with patch('accounts.views.send_mail', side_effect=ValueError('secret 123456')), \
             patch('accounts.views.secrets.randbelow', return_value=123456), \
             self.assertLogs('accounts.views', level='ERROR') as logs, self.captureOnCommitCallbacks(execute=True):
            response = self.client.post('/api/forgot-password/', {'email': self.email}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('123456', str(response.data))
        self.assertNotIn('123456', str(logs.output))

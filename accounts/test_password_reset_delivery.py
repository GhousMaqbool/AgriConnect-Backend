from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from .models import UserProfile
from .views import RESET_GENERIC_MESSAGE, deliver_password_reset_code


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', DEFAULT_FROM_EMAIL='sender@example.com')
class PasswordResetDeliveryTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.email = 'recipient@example.com'
        self.user = User.objects.create_user(username='recipient', email=self.email, password='original-password')
        self.profile = UserProfile.objects.create(user=self.user, role='farmer', is_email_verified=True)

    def request(self, email=None):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post('/api/forgot-password/', {'email': email or self.email})

    def test_plain_text_email_is_queued_in_django_outbox(self):
        with patch('accounts.views.secrets.randbelow', return_value=12345) as random:
            response = self.request(' Recipient@Example.com ')
        random.assert_called_once_with(1000000)
        self.assertEqual(response.data, {'message': RESET_GENERIC_MESSAGE})
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.from_email, 'sender@example.com')
        self.assertEqual(message.to, [self.email])
        self.assertEqual(message.content_subtype, 'plain')
        self.assertIn('012345', message.body)
        self.assertIn('10 minutes', message.body)
        self.assertIn('Ignore this email if you did not request', message.body)
        self.assertNotIn('012345', str(response.data))
        self.profile.refresh_from_db()
        self.assertNotEqual(self.profile.reset_otp, '012345')
        self.assertEqual(len(self.profile.reset_otp), 64)

    def test_no_email_for_unknown_inactive_or_profileless_users(self):
        User.objects.create_user(username='no-profile', email='no-profile@example.com')
        self.user.is_active = False
        self.user.save(update_fields=['is_active'])
        for email in (self.email, 'missing@example.com', 'no-profile@example.com'):
            self.assertEqual(self.request(email).data, {'message': RESET_GENERIC_MESSAGE})
        self.assertEqual(mail.outbox, [])

    def test_delivery_failure_is_generic_and_logs_no_secrets(self):
        with patch('accounts.views.send_mail', side_effect=RuntimeError('012345 smtp-password reset-token')), patch('accounts.views.secrets.randbelow', return_value=12345), self.assertLogs('accounts.views', level='ERROR') as logs:
            response = self.request()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, self.request('missing@example.com').data)
        for secret in ('012345', 'smtp-password', 'reset-token', self.email):
            self.assertNotIn(secret, str(logs.output) + str(response.data))
        self.assertEqual(self.request().status_code, 429)

    def test_zero_sent_is_logged_without_contents(self):
        with patch('accounts.views.send_mail', return_value=0), self.assertLogs('accounts.views', level='ERROR') as logs:
            self.assertFalse(deliver_password_reset_code(self.email, '012345'))
        self.assertNotIn('012345', str(logs.output))
        self.assertNotIn(self.email, str(logs.output))

    @override_settings(EMAIL_BACKEND='accounts.email_backend.RedactedConsoleEmailBackend', EMAIL_HOST='', EMAIL_HOST_PASSWORD='smtp-password')
    def test_console_fallback_redacts_body_and_recipient(self):
        output = StringIO()
        with redirect_stdout(output), patch('accounts.views.secrets.randbelow', return_value=12345), patch('smtplib.SMTP') as smtp:
            self.assertEqual(self.request().status_code, 200)
        smtp.assert_not_called()
        self.assertIn('content redacted', output.getvalue())
        for secret in ('012345', self.email, 'smtp-password'):
            self.assertNotIn(secret, output.getvalue())

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend', EMAIL_HOST='smtp.example.com', EMAIL_PORT=587, EMAIL_USE_TLS=True, EMAIL_HOST_USER='smtp-user', EMAIL_HOST_PASSWORD='smtp-password')
    def test_smtp_uses_configured_connection_tls_and_credentials(self):
        with patch('smtplib.SMTP') as smtp, patch('accounts.views.secrets.randbelow', return_value=12345):
            self.assertEqual(self.request().status_code, 200)
        self.assertEqual(smtp.call_args.args, ('smtp.example.com', 587))
        smtp.return_value.starttls.assert_called_once()
        smtp.return_value.login.assert_called_once_with('smtp-user', 'smtp-password')
        smtp.return_value.sendmail.assert_called_once()
        self.assertIn(b'012345', smtp.return_value.sendmail.call_args.args[2])

    def test_invalid_input_does_not_queue_mail(self):
        self.assertEqual(self.request('not-an-email').status_code, 400)
        self.assertEqual(mail.outbox, [])

    def test_email_is_not_sent_before_transaction_commit(self):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post('/api/forgot-password/', {'email': self.email})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(mail.outbox, [])
        self.assertEqual(len(mail.outbox), 1)

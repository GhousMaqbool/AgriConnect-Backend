from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.db import connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.tokens import RefreshToken

from .models import PasswordResetRateLimit, UserProfile
from .views import RESET_GENERIC_MESSAGE, reset_code_valid, reset_token_valid


FORGOT = '/api/forgot-password/'
VERIFY = '/api/verify-reset-otp/'
RESET = '/api/reset-password/'
NEW_PASSWORD = 'Different-72!secure-password'


class ResetFixtures:
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.email = 'reset@example.com'
        self.user = User.objects.create_user(username='reset', email=self.email, password='Original-43!secret')
        self.profile = UserProfile.objects.create(user=self.user, role='farmer', is_email_verified=True)
        self.now = timezone.now()
        self.clock = self.enterContext(patch('accounts.views.timezone.now', return_value=self.now))
        self.random = self.enterContext(patch('accounts.views.secrets.randbelow', return_value=12345))

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)
        self.clock.return_value = self.now

    def forgot(self, email=None, ip='192.0.2.1', **headers):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(FORGOT, {'email': email or self.email}, format='json', REMOTE_ADDR=ip, **headers)

    def verify(self, code='012345', email=None, **kwargs):
        return self.client.post(VERIFY, {'email': email or self.email, 'otp': code}, format='json', **kwargs)

    def reset(self, token, email=None, password=NEW_PASSWORD):
        return self.client.post(RESET, {'email': email or self.email, 'reset_token': token, 'new_password': password}, format='json')

    def token(self):
        self.assertEqual(self.forgot().status_code, 200)
        response = self.verify()
        self.assertEqual(response.status_code, 200, response.data)
        return response.data['reset_token']


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class PasswordResetTests(ResetFixtures, TestCase):
    def test_generic_response_for_active_unknown_and_inactive(self):
        active = self.forgot()
        unknown = self.forgot('missing@example.com')
        self.user.is_active = False
        self.user.save(update_fields=['is_active'])
        self.advance(60)
        inactive = self.forgot()
        for response in (active, unknown, inactive):
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data, {'message': RESET_GENERIC_MESSAGE})
            self.assertNotIn('012345', str(response.data))
        self.assertEqual(len(mail.outbox), 1)

    def test_expired_authorization_header_does_not_change_public_contract(self):
        response = self.forgot(HTTP_AUTHORIZATION='Bearer invalid')
        self.assertEqual(response.status_code, 200)
        verified = self.verify(HTTP_AUTHORIZATION='Bearer invalid')
        self.assertEqual(verified.status_code, 200)

    def test_hashes_expiries_and_exact_success_fields(self):
        self.forgot()
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.reset_otp_expiry, self.now + timedelta(minutes=10))
        self.assertEqual(len(self.profile.reset_otp), 64)
        self.assertNotIn('012345', self.profile.reset_otp)
        self.advance(599)
        with patch('accounts.views.secrets.token_urlsafe', return_value='random-reset-credential') as random:
            verified = self.verify()
        random.assert_called_once_with(32)
        self.assertEqual(verified.data, {'message': 'OTP verified successfully', 'reset_token': 'random-reset-credential'})
        self.profile.refresh_from_db()
        self.assertIsNone(self.profile.reset_otp)
        self.assertIsNone(self.profile.reset_otp_expiry)
        self.assertFalse(self.profile.is_reset_otp_verified)
        self.assertNotEqual(self.profile.reset_token_hash, verified.data['reset_token'])
        self.assertEqual(len(self.profile.reset_token_hash), 64)
        self.assertEqual(self.profile.reset_token_expiry, self.now + timedelta(minutes=10))

    def test_otp_expires_at_ten_minutes(self):
        self.forgot()
        self.advance(600)
        self.assertEqual(self.verify().status_code, 400)
        self.profile.refresh_from_db()
        self.assertIsNone(self.profile.reset_otp)
        self.assertIsNone(self.profile.reset_token_hash)

    def test_reset_token_expires_at_ten_minutes(self):
        token = self.token()
        self.advance(600)
        self.assertEqual(self.reset(token).status_code, 400)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('Original-43!secret'))

    def test_valid_reset_just_before_expiry(self):
        token = self.token()
        self.advance(599)
        self.assertEqual(self.reset(token).status_code, 200)

    def test_five_wrong_attempts_invalidate_otp(self):
        self.forgot()
        for attempt in range(1, 6):
            response = self.verify('654321')
            self.assertEqual(response.status_code, 400)
            self.assertNotIn('654321', str(response.data))
            self.profile.refresh_from_db()
            self.assertEqual(self.profile.reset_otp_attempts, attempt)
        self.assertIsNone(self.profile.reset_otp)
        self.assertEqual(self.verify().status_code, 400)
        self.assertIsNone(self.profile.reset_token_hash)

    def test_correct_fifth_attempt_is_accepted(self):
        self.forgot()
        for _ in range(4):
            self.assertEqual(self.verify('654321').status_code, 400)
        self.assertEqual(self.verify().status_code, 200)

    def test_otp_is_single_use_and_does_not_rotate_existing_token_on_replay(self):
        token = self.token()
        self.profile.refresh_from_db()
        stored = self.profile.reset_token_hash
        self.assertEqual(self.verify().status_code, 400)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.reset_token_hash, stored)
        self.assertEqual(self.reset(token).status_code, 200)

    def test_reset_token_required_old_otp_no_longer_authorizes_reset(self):
        self.forgot()
        response = self.client.post(RESET, {'email': self.email, 'otp': '012345', 'new_password': NEW_PASSWORD})
        self.assertEqual(response.status_code, 400)
        self.assertIn('reset_token', response.data)
        self.assertEqual(self.reset('012345').status_code, 400)
        token = self.verify().data['reset_token']
        self.assertEqual(self.reset(token).status_code, 200)
        self.assertEqual(self.reset(token).status_code, 400)
        self.profile.refresh_from_db()
        self.assertIsNone(self.profile.reset_token_hash)
        self.assertIsNone(self.profile.reset_token_expiry)

    def test_resend_invalidates_previous_code_and_previous_token(self):
        self.forgot()
        self.advance(60)
        self.random.return_value = 222222
        self.assertEqual(self.forgot().status_code, 200)
        self.assertEqual(self.verify('012345').status_code, 400)
        token = self.verify('222222').data['reset_token']
        self.advance(60)
        self.random.return_value = 333333
        self.assertEqual(self.forgot().status_code, 200)
        self.assertEqual(self.reset(token).status_code, 400)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.reset_otp_attempts, 0)
        self.assertEqual(self.verify('333333').status_code, 200)

    def test_resend_after_lockout_issues_a_fresh_challenge(self):
        self.forgot()
        for _ in range(5):
            self.verify('654321')
        self.advance(60)
        self.random.return_value = 222222
        self.assertEqual(self.forgot().status_code, 200)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.reset_otp_attempts, 0)
        self.assertEqual(self.verify('222222').status_code, 200)

    def test_cooldown_is_exactly_sixty_seconds_and_normalizes_email(self):
        self.forgot()
        self.advance(59)
        response = self.forgot(' RESET@EXAMPLE.COM ', ip='192.0.2.2')
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response['Retry-After'], '1')
        self.assertIn('60 seconds', response.data['error'])
        self.advance(1)
        self.assertEqual(self.forgot().status_code, 200)
        self.assertEqual(len(mail.outbox), 2)

    def test_hourly_email_limit_across_different_ips(self):
        for index in range(5):
            self.assertEqual(self.forgot(ip=f'192.0.2.{index}').status_code, 200)
            self.advance(60)
        response = self.forgot(ip='192.0.2.99')
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response['Retry-After'], '3300')
        self.assertEqual(len(mail.outbox), 5)
        self.advance(3300)
        self.assertEqual(self.forgot(ip='192.0.2.99').status_code, 200)

    def test_hourly_ip_limit_across_different_emails_ignores_spoofed_header(self):
        for index in range(5):
            self.assertEqual(self.forgot(f'missing-{index}@example.com', HTTP_X_FORWARDED_FOR=f'192.0.2.{index}').status_code, 200)
        response = self.forgot('another@example.com', HTTP_X_FORWARDED_FOR='192.0.2.99')
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response['Retry-After'], '3600')
        self.assertEqual(mail.outbox, [])

    def test_hourly_limit_is_rolling_not_a_fixed_window(self):
        for index, delta in enumerate((0, 900, 900, 900, 800)):
            self.advance(delta)
            self.assertEqual(self.forgot(f'email-{index}@example.com').status_code, 200)
        self.advance(100)
        self.assertEqual(self.forgot('sixth@example.com').status_code, 200)
        self.assertEqual(self.forgot('seventh@example.com').status_code, 429)
        self.advance(900)
        self.assertEqual(self.forgot('seventh@example.com').status_code, 200)

    def test_throttled_request_preserves_otp_and_expiry(self):
        self.forgot()
        self.profile.refresh_from_db()
        before = (self.profile.reset_otp, self.profile.reset_otp_expiry)
        self.random.return_value = 222222
        self.assertEqual(self.forgot().status_code, 429)
        self.profile.refresh_from_db()
        self.assertEqual((self.profile.reset_otp, self.profile.reset_otp_expiry), before)
        self.assertEqual(self.verify().status_code, 200)

    def test_rate_identities_are_hashed_and_unknown_accounts_are_limited(self):
        self.assertEqual(self.forgot('missing@example.com').status_code, 200)
        self.assertEqual(self.forgot('missing@example.com').status_code, 429)
        rows = list(PasswordResetRateLimit.objects.values())
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(len(row['key']) == 64 for row in rows))
        self.assertNotIn('missing@example.com', str(rows))
        self.assertNotIn('192.0.2.1', str(rows))

    def test_inactive_users_cannot_verify_or_reset_existing_challenges(self):
        self.forgot()
        self.user.is_active = False
        self.user.save(update_fields=['is_active'])
        self.assertEqual(self.verify().status_code, 400)
        self.user.is_active = True
        self.user.save(update_fields=['is_active'])
        token = self.verify().data['reset_token']
        self.user.is_active = False
        self.user.save(update_fields=['is_active'])
        self.assertEqual(self.reset(token).status_code, 400)

    def test_token_bound_to_email_and_current_password(self):
        token = self.token()
        other = User.objects.create_user(username='other', email='other@example.com', password='Original-43!secret')
        UserProfile.objects.create(user=other, role='farmer')
        self.assertEqual(self.reset(token, email=other.email).status_code, 400)
        self.user.set_password('Changed-through-admin-67!')
        self.user.save(update_fields=['password'])
        self.assertEqual(self.reset(token).status_code, 400)

    def test_django_password_validators_and_spaces(self):
        token = self.token()
        for password in ('short', '12345678', 'password', self.email):
            response = self.reset(token, password=password)
            self.assertEqual(response.status_code, 400)
            self.assertIn('new_password', response.data)
            self.assertNotIn(token, str(response.data))
        password = ' ' + NEW_PASSWORD + ' '
        self.assertEqual(self.reset(token, password=password).status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(password))
        self.assertFalse(self.user.check_password(NEW_PASSWORD))

    def test_all_outstanding_refresh_tokens_blacklisted_only_for_reset_user(self):
        first = str(RefreshToken.for_user(self.user))
        second = str(RefreshToken.for_user(self.user))
        other = User.objects.create_user(username='other', email='other@example.com')
        UserProfile.objects.create(user=other, role='buyer', is_email_verified=True)
        other_token = str(RefreshToken.for_user(other))
        response = self.reset(self.token())
        self.assertEqual(response.data, {'message': 'Password reset successfully'})
        self.assertEqual(BlacklistedToken.objects.filter(token__user=self.user).count(), 2)
        for token in (first, second):
            self.assertEqual(self.client.post('/api/token/refresh/', {'refresh': token}).status_code, 401)
        self.assertEqual(self.client.post('/api/token/refresh/', {'refresh': other_token}).status_code, 200)
        self.assertEqual(self.client.post('/api/login/', {'email': self.email, 'password': NEW_PASSWORD}).status_code, 200)

    def test_revocation_failure_rolls_back_password_and_token_consumption(self):
        token = self.token()
        RefreshToken.for_user(self.user)
        with patch('accounts.views.BlacklistedToken.objects.bulk_create', side_effect=RuntimeError('failure')), self.assertRaises(RuntimeError):
            self.reset(token)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('Original-43!secret'))
        self.assertEqual(self.reset(token).status_code, 200)

    def test_authenticated_password_change_clears_pending_reset_token(self):
        token = self.token()
        access = str(RefreshToken.for_user(self.user).access_token)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {access}')
        response = self.client.post('/api/change-password/', {'current_password': 'Original-43!secret', 'new_password': NEW_PASSWORD})
        self.assertEqual(response.status_code, 200)
        self.profile.refresh_from_db()
        self.assertIsNone(self.profile.reset_token_hash)
        self.assertIsNone(self.profile.reset_token_expiry)
        self.assertEqual(self.reset(token).status_code, 400)

    def test_constant_time_comparison_is_used_for_known_and_unknown_challenges(self):
        token = self.token()
        self.profile.refresh_from_db()
        from django.utils.crypto import constant_time_compare
        with patch('accounts.views.constant_time_compare', wraps=constant_time_compare) as compare:
            self.assertTrue(reset_token_valid(self.profile, self.email, token))
            self.assertFalse(reset_token_valid(None, self.email, token))
            self.assertFalse(reset_code_valid(self.profile, self.email, '012345'))
            self.assertFalse(reset_code_valid(None, self.email, '012345'))
        self.assertEqual(compare.call_count, 4)

    def test_invalid_formats_and_missing_fields_are_rejected_without_echo(self):
        self.forgot()
        for value in ('', '12345', '1234567', 'abcdef', ' 012345', '٠١٢٣٤٥'):
            response = self.verify(value)
            self.assertEqual(response.status_code, 400)
            self.assertIn('otp', response.data)
        for payload in ({}, {'email': self.email}, {'email': self.email, 'reset_token': 'secret'}):
            response = self.client.post(RESET, payload)
            self.assertEqual(response.status_code, 400)
            self.assertNotIn('secret', str(response.data))
        self.assertEqual(self.verify().status_code, 200)

    def test_rolled_back_request_does_not_send_email_or_keep_code(self):
        with self.captureOnCommitCallbacks(execute=True):
            with self.assertRaises(RuntimeError), transaction.atomic():
                self.assertEqual(self.client.post(FORGOT, {'email': self.email}).status_code, 200)
                raise RuntimeError('rollback')
        self.profile.refresh_from_db()
        self.assertIsNone(self.profile.reset_otp)
        self.assertEqual(mail.outbox, [])
        self.assertEqual(PasswordResetRateLimit.objects.count(), 0)

    def test_verify_and_reset_additional_request_budget_is_shared(self):
        for _ in range(20):
            self.assertEqual(self.verify(email='unknown@example.com').status_code, 400)
        response = self.reset('invalid', email='unknown@example.com')
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response['Retry-After'], '3600')


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class PasswordResetConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='concurrent', email='concurrent@example.com', password='Original-43!secret')
        UserProfile.objects.create(user=self.user, role='farmer', is_email_verified=True)

    def race(self, path, payloads):
        barrier = Barrier(len(payloads), timeout=10)
        def submit(payload):
            try:
                barrier.wait()
                return APIClient().post(path, payload, format='json').status_code
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=len(payloads)) as pool:
            return sorted(pool.map(submit, payloads))

    @skipUnlessDBFeature('has_select_for_update')
    def test_concurrent_resends_send_once(self):
        outcomes = self.race(FORGOT, [{'email': self.user.email}] * 2)
        self.assertEqual(outcomes, [200, 429])
        self.assertEqual(len(mail.outbox), 1)

    @skipUnlessDBFeature('has_select_for_update')
    def test_otp_and_token_are_single_use_under_concurrent_requests(self):
        with patch('accounts.views.secrets.randbelow', return_value=12345), patch('accounts.views.secrets.token_urlsafe', return_value='concurrent-reset-token'):
            self.assertEqual(APIClient().post(FORGOT, {'email': self.user.email}).status_code, 200)
            self.assertEqual(self.race(VERIFY, [{'email': self.user.email, 'otp': '012345'}] * 2), [200, 400])
        payload = {'email': self.user.email, 'reset_token': 'concurrent-reset-token', 'new_password': NEW_PASSWORD}
        self.assertEqual(self.race(RESET, [payload, payload]), [200, 400])

    @skipUnlessDBFeature('has_select_for_update')
    def test_concurrent_ip_requests_cannot_exceed_five(self):
        payloads = [{'email': f'unknown-{index}@example.com'} for index in range(6)]
        self.assertEqual(self.race(FORGOT, payloads), [200] * 5 + [429])


class PasswordResetMigrationTests(TransactionTestCase):
    def test_migration_invalidates_legacy_challenges_preserves_account_data(self):
        executor = MigrationExecutor(connection)
        targets = executor.loader.graph.leaf_nodes()
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(targets))
        previous = [('accounts', '0008_login_rate_limit')]
        executor.migrate(previous)
        old_apps = executor.loader.project_state(previous).apps
        now = timezone.now()
        user = old_apps.get_model('auth', 'User').objects.create(username='legacy-reset', email='legacy@example.com', password='existing-encoded-password')
        profile = old_apps.get_model('accounts', 'UserProfile').objects.create(
            user_id=user.pk, role='farmer', reset_otp='123456', reset_otp_expiry=now + timedelta(minutes=5),
            is_reset_otp_verified=True, email_otp='existing-verification-hash', email_otp_expiry=now + timedelta(minutes=5),
            is_email_verified=True,
        )
        old_apps.get_model('accounts', 'PasswordResetRateLimit').objects.create(key='a' * 64, window_start=now, sends=2, requests=3)
        old_apps.get_model('accounts', 'PasswordResetRateLimit').objects.create(key='b' * 64, window_start=now - timedelta(hours=2), sends=3, requests=4)
        outstanding = OutstandingToken.objects.create(user_id=user.pk, jti='legacy-refresh', token='existing-refresh-token', created_at=now, expires_at=now + timedelta(days=1))
        before = old_apps.get_model('auth', 'User').objects.values().get(pk=user.pk)
        MigrationExecutor(connection).migrate(targets)
        self.assertEqual(User.objects.values().get(pk=user.pk), before)
        self.assertTrue(OutstandingToken.objects.filter(pk=outstanding.pk, token='existing-refresh-token').exists())
        self.assertEqual(BlacklistedToken.objects.count(), 0)
        current = UserProfile.objects.get(pk=profile.pk)
        self.assertIsNone(current.reset_otp)
        self.assertIsNone(current.reset_otp_expiry)
        self.assertIsNone(current.reset_token_hash)
        self.assertIsNone(current.reset_token_expiry)
        self.assertFalse(current.is_reset_otp_verified)
        self.assertEqual(current.reset_otp_attempts, 0)
        self.assertEqual(current.email_otp, 'existing-verification-hash')
        self.assertEqual(current.email_otp_expiry, profile.email_otp_expiry)
        self.assertTrue(current.is_email_verified)
        recent = PasswordResetRateLimit.objects.get(key='a' * 64)
        self.assertEqual(len(recent.send_times), 3)
        self.assertEqual(PasswordResetRateLimit.objects.get(key='b' * 64).send_times, [])

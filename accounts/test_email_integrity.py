from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from io import StringIO
from threading import Barrier
from unittest.mock import patch

from django.apps import apps
from django.contrib.auth.models import User
from django.core.management import call_command, CommandError
from django.db import connection, connections, IntegrityError, transaction
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient


migration = import_module("accounts.migrations.0007_user_email_integrity")


class EmailIntegrityTests(TestCase):
    def test_admin_edit_rejects_case_variant_without_overwriting(self):
        from .admin import AccountChangeForm

        User.objects.create(username="original", email="Mixed@Example.com")
        other = User.objects.create(username="other", email="other@example.com")
        form = AccountChangeForm(
            data={"username": other.username, "email": " MIXED@example.com "},
            instance=other,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)
        other.refresh_from_db()
        self.assertEqual(other.email, "other@example.com")

    def test_direct_writes_and_updates_cannot_duplicate_case_variants(self):
        original = User.objects.create(username="original", email="Mixed@Example.com")
        other = User.objects.create(username="other", email="other@example.com")
        before = list(User.objects.order_by("pk").values())
        for action in (
            lambda: User.objects.create(username="duplicate", email="mixed@example.COM"),
            lambda: User.objects.filter(pk=other.pk).update(email="MIXED@example.com"),
        ):
            with self.assertRaises(IntegrityError), transaction.atomic():
                action()
        self.assertEqual(list(User.objects.order_by("pk").values()), before)
        for email in (" mixed@example.com", "other@example.com\t", "\nnew@example.com"):
            with self.assertRaises(IntegrityError), transaction.atomic():
                User.objects.create(username="padded", email=email)
        User.objects.create(username="blank1", email="")
        User.objects.create(username="blank2", email="")
        self.assertEqual(User.objects.get(pk=original.pk).email, "Mixed@Example.com")

    def test_conflicted_migration_stops_without_changing_accounts(self):
        # DDL is transactional on PostgreSQL. Roll back to the installed schema
        # after simulating the pre-migration database with incompatible records.
        with transaction.atomic():
            with connection.schema_editor() as editor:
                migration.uninstall(apps, editor)
                User.objects.create(username="one", email="Duplicate@example.com")
                User.objects.create(username="two", email="duplicate@example.COM")
                User.objects.create(username="padded", email=" spaced@example.com ")
                before = list(User.objects.order_by("pk").values())
                output = StringIO()
                with self.assertRaises(CommandError):
                    call_command("audit_account_emails", stdout=output)
                self.assertNotIn("@", output.getvalue())
                with self.assertRaisesRegex(RuntimeError, "M-14 blocked"):
                    migration.install(apps, editor)
                self.assertEqual(list(User.objects.order_by("pk").values()), before)
            transaction.set_rollback(True)

    def test_compatible_migration_preserves_case_and_credentials(self):
        user = User.objects.create_user(username="original", email="Mixed@Example.com", password="test-password")
        before = User.objects.values().get(pk=user.pk)
        with transaction.atomic():
            with connection.schema_editor() as editor:
                migration.uninstall(apps, editor)
                migration.install(apps, editor)
                self.assertEqual(User.objects.values().get(pk=user.pk), before)
            transaction.set_rollback(True)

    def test_signup_normalizes_and_reports_duplicates_without_overwriting(self):
        payload = {
            "email": " New@Example.com ", "username": "New", "role": "buyer",
            "password": "sample-password", "password2": "sample-password",
        }
        client = APIClient()
        with patch("accounts.views.send_otp_email") as send:
            self.assertEqual(client.post("/api/register/", payload).status_code, 201)
            user = User.objects.get(email="new@example.com")
            before = User.objects.values().get(pk=user.pk)
            response = client.post("/api/register/", {**payload, "email": "NEW@example.COM"})
            self.assertEqual(response.status_code, 400)
            self.assertIn("email", response.data)
            self.assertEqual(User.objects.values().get(pk=user.pk), before)
            send.assert_called_once()


class EmailConcurrencyTests(TransactionTestCase):
    def test_google_and_password_signup_share_one_identity(self):
        barrier = Barrier(2, timeout=10)
        payload = {
            "email": " MIXED@example.com ", "username": "New", "role": "buyer",
            "password": "sample-password", "password2": "sample-password",
        }

        def signup(index):
            try:
                barrier.wait()
                path, body = ("/api/register/", payload) if index == 0 else (
                    "/api/google-login/", {"id_token": "test", "role": "buyer"},
                )
                return APIClient().post(path, body, REMOTE_ADDR=f"192.0.2.{index}").status_code
            finally:
                connections.close_all()

        with patch("accounts.views.send_otp_email"), patch(
            "accounts.views.google_id_token.verify_oauth2_token",
            return_value={"email": "Mixed@Example.com", "email_verified": True},
        ), ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = tuple(pool.map(signup, (0, 1)))
        self.assertIn(outcomes, ((201, 403), (201, 409), (400, 200)))
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(User.objects.get().email, "mixed@example.com")

    def test_database_arbitrates_concurrent_direct_inserts(self):
        barrier = Barrier(2, timeout=10)

        def insert(index):
            try:
                barrier.wait()
                with transaction.atomic():
                    User.objects.create(
                        username=f"account{index}",
                        email=("Race@Example.com", "race@example.COM")[index],
                    )
                return "created"
            except IntegrityError:
                return "conflict"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(insert, (0, 1))), ["conflict", "created"])
        self.assertEqual(User.objects.count(), 1)

from django.contrib.auth.models import User

from support.models import SupportTicket
from support.serializers import SupportTicketSerializer

from .base import AdminAPITestCase


class AdminSupportTests(AdminAPITestCase):
    list_url = "/api/admin/support/"
    ticket_fields = {
        "id", "user_name", "user_role", "message", "status", "status_display",
        "created_at", "updated_at", "resolved_at",
    }

    def setUp(self):
        self.admin = self.make_user("admin", role="admin", is_staff=True)
        self.farmer = self.make_user("farmer")
        self.ticket = SupportTicket.objects.create(user=self.farmer, message="Help needed")
        self.detail_url = f"{self.list_url}{self.ticket.pk}/"

    def test_serializer_uses_profile_role_for_every_role(self):
        for role in ("farmer", "buyer", "admin"):
            with self.subTest(role=role):
                user = self.make_user(f"ticket-{role}", role=role)
                # An unrelated User attribute must never override the profile.
                user.role = "incorrect"
                ticket = SupportTicket.objects.create(user=user, message="Help")
                data = SupportTicketSerializer(ticket).data
                self.assertEqual(data["user_role"], role)
                self.assertEqual(set(data), self.ticket_fields)

    def test_missing_profile_serializes_as_null_on_all_admin_responses(self):
        user = User.objects.create_user(username="no-profile", email="no-profile@example.com")
        ticket = SupportTicket.objects.create(user=user, message="Legacy ticket")
        self.assertIsNone(SupportTicketSerializer(ticket).data["user_role"])
        self.authenticate(self.admin)
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, 200)
        row = next(row for row in response.data["results"] if row["id"] == ticket.pk)
        self.assertIsNone(row["user_role"])
        url = f"{self.list_url}{ticket.pk}/"
        for response in (
            self.client.get(url),
            self.client.patch(url, {"status": "resolved"}, format="json"),
        ):
            self.assertEqual(response.status_code, 200)
            self.assertEqual(set(response.data), self.ticket_fields)
            self.assertIsNone(response.data["user_role"])
        self.assertFalse(User.objects.filter(
            pk=user.pk, profile__isnull=False,
        ).exists())

    def test_primary_admin_list_detail_and_filters_preserve_contract(self):
        self.authenticate(self.admin)
        response = self.client.get(self.list_url, {"status": "pending", "search": "Help"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.data), {"count", "next", "previous", "results"})
        self.assertEqual(response.data["count"], 1)
        detail = self.client.get(self.detail_url)
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(response.data["results"], [detail.data])
        self.assertEqual(set(detail.data), self.ticket_fields)
        self.assertEqual(detail.data["user_role"], "farmer")
        self.assertEqual(detail.data["user_name"], self.farmer.email)
        self.assertEqual(detail.data["status_display"], "Pending")

    def test_status_updates_repeated_resolution_and_reopening_are_unchanged(self):
        self.authenticate(self.admin)
        resolved_at = None
        for status, display in (
            ("in_progress", "In Progress"), ("resolved", "Resolved"),
            ("resolved", "Resolved"), ("pending", "Pending"),
        ):
            response = self.client.patch(self.detail_url, {"status": status}, format="json")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(set(response.data), self.ticket_fields)
            self.assertEqual(response.data["user_role"], "farmer")
            self.assertEqual(response.data["status"], status)
            self.assertEqual(response.data["status_display"], display)
            self.ticket.refresh_from_db()
            self.assertEqual(self.ticket.status, status)
            self.assertEqual(self.ticket.message, "Help needed")
            self.assertEqual(self.ticket.user_id, self.farmer.pk)
            if status == "resolved":
                self.assertIsNotNone(self.ticket.resolved_at)
                if resolved_at is not None:
                    self.assertEqual(self.ticket.resolved_at, resolved_at)
                resolved_at = self.ticket.resolved_at
            else:
                self.assertIsNone(self.ticket.resolved_at)
                self.assertIsNone(response.data["resolved_at"])
        original = SupportTicket.objects.values().get(pk=self.ticket.pk)
        response = self.client.patch(self.detail_url, {"status": "closed"}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data, {
            "detail": "Invalid status. Allowed values are: pending, in_progress, resolved.",
        })
        self.assertEqual(SupportTicket.objects.values().get(pk=self.ticket.pk), original)

    def assert_admin_access_denied(self, expected_status):
        original = SupportTicket.objects.values().get(pk=self.ticket.pk)
        for response in (
            self.client.get(self.list_url), self.client.get(self.detail_url),
            self.client.patch(self.detail_url, {"status": "resolved"}, format="json"),
        ):
            self.assertEqual(response.status_code, expected_status)
        self.assertEqual(SupportTicket.objects.values().get(pk=self.ticket.pk), original)

    def test_anonymous_and_non_primary_accounts_cannot_read_or_update(self):
        self.assert_admin_access_denied(401)
        for role, staff, superuser in (
            ("farmer", False, False), ("buyer", False, False),
            ("admin", True, False), ("admin", True, True),
        ):
            with self.subTest(role=role, staff=staff, superuser=superuser):
                user = self.make_user(f"denied-{role}-{superuser}", role=role,
                                      is_staff=staff, is_superuser=superuser)
                self.authenticate(user)
                self.assert_admin_access_denied(403)

    def test_primary_admin_requires_current_eligibility_and_configuration(self):
        self.authenticate(self.admin)
        for email in ("", "other@example.com"):
            with self.subTest(email=email), self.settings(PRIMARY_ADMIN_EMAIL=email):
                self.assert_admin_access_denied(403)
        self.admin.is_staff = False
        self.admin.save(update_fields=["is_staff"])
        self.assert_admin_access_denied(403)
        self.admin.is_staff = True
        self.admin.save(update_fields=["is_staff"])
        for role, verified in (("farmer", True), ("buyer", True), ("admin", False)):
            self.admin.profile.role = role
            self.admin.profile.is_email_verified = verified
            self.admin.profile.save(update_fields=["role", "is_email_verified"])
            self.assert_admin_access_denied(403)
        self.admin.profile.delete()
        self.assert_admin_access_denied(403)
        self.admin.is_active = False
        self.admin.save(update_fields=["is_active"])
        self.assert_admin_access_denied(401)

    def test_customer_endpoints_keep_ownership_and_read_only_role_status(self):
        self.authenticate(self.farmer)
        response = self.client.post("/api/support/tickets/", {
            "message": "Customer request", "user_role": "admin", "status": "resolved",
        }, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(set(response.data), self.ticket_fields)
        self.assertEqual(response.data["user_role"], "farmer")
        self.assertEqual(response.data["status"], "pending")
        url = f"/api/support/tickets/{response.data['id']}/"
        self.assertEqual(self.client.get(url).data, response.data)
        self.authenticate(self.make_user("other-buyer", role="buyer"))
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get("/api/support/tickets/").data, [])

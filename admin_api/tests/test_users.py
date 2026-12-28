from notifications_app.models import Notification

from .base import AdminAPITestCase


class UserManagementTests(AdminAPITestCase):
    def setUp(self):
        self.admin = self.make_user("admin", role="admin", is_staff=True)
        self.authenticate(self.admin)

    def test_pagination_search_and_filters(self):
        farmer = self.make_user("alpha-farmer", role="farmer", verified=True)
        self.make_user("beta-buyer", role="buyer", verified=False, active=False)
        response = self.client.get("/api/admin/users/?page_size=1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["results"]), 1)
        self.assertEqual(self.client.get("/api/admin/users/?search=alpha").data["count"], 1)
        self.assertEqual(self.client.get("/api/admin/users/?role=farmer").data["count"], 1)
        self.assertEqual(self.client.get("/api/admin/users/?is_active=false").data["count"], 1)
        self.assertEqual(self.client.get("/api/admin/users/?is_verified=false").data["count"], 1)
        detail = self.client.get(f"/api/admin/users/{farmer.id}/").data
        self.assertNotIn("password", detail)
        self.assertNotIn("email_otp", detail)

    def test_invalid_filters_return_400(self):
        for query in ("role=seller", "is_active=maybe", "date_from=bad", "ordering=password"):
            self.assertEqual(self.client.get(f"/api/admin/users/?{query}").status_code, 400)

    def test_self_disable_and_inactive_admin_writes_are_blocked(self):
        self.assertEqual(
            self.client.patch(f"/api/admin/users/{self.admin.id}/status/", {"is_active": False}, format="json").status_code,
            400,
        )
        other_admin = self.make_user("other-admin", role="admin", is_staff=True)
        self.admin.is_active = False
        self.admin.save()
        self.assertEqual(
            self.client.patch(f"/api/admin/users/{other_admin.id}/status/", {"is_active": False}, format="json").status_code,
            401,
        )
        other_admin.refresh_from_db()
        self.assertTrue(other_admin.is_active)

    def test_status_update_only_changes_active(self):
        user = self.make_user("target")
        invalid = self.client.patch(
            f"/api/admin/users/{user.id}/status/",
            {"is_active": False, "is_staff": True},
            format="json",
        )
        self.assertEqual(invalid.status_code, 400)
        response = self.client.patch(f"/api/admin/users/{user.id}/status/", {"is_active": False}, format="json")
        self.assertEqual(response.status_code, 200)
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.assertFalse(user.is_staff)

    def test_unsafe_and_safe_deletion(self):
        unsafe = self.make_user("unsafe")
        Notification.objects.create(user=unsafe, title="Notice", message="Message")
        response = self.client.delete(f"/api/admin/users/{unsafe.id}/")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["dependencies"]["notifications"], 1)
        safe = self.make_user("safe")
        self.assertEqual(self.client.delete(f"/api/admin/users/{safe.id}/").status_code, 204)

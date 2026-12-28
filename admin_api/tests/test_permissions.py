from .base import AdminAPITestCase


class AdminPermissionTests(AdminAPITestCase):
    url = "/api/admin/dashboard/"

    def test_anonymous_is_unauthorized(self):
        self.assertEqual(self.client.get(self.url).status_code, 401)

    def test_non_staff_roles_are_forbidden(self):
        for role in ("farmer", "buyer", "admin"):
            user = self.make_user(f"nonstaff-{role}", role=role)
            self.authenticate(user)
            self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_primary_admin_and_configuration_changes(self):
        admin = self.make_user("admin", role="admin", is_staff=True)
        self.authenticate(admin)
        with self.settings(PRIMARY_ADMIN_EMAIL="  ADMIN@Example.com "):
            self.assertEqual(self.client.get(self.url).status_code, 200)
        for email in ("", "  ", "someone-else@example.com"):
            with self.subTest(email=email), self.settings(PRIMARY_ADMIN_EMAIL=email):
                self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_wrong_email_denies_staff_and_superusers_including_writes(self):
        target = self.make_user("target")
        for name in ("staff", "superuser"):
            with self.subTest(name=name):
                user = self.make_user(name, role="admin", is_staff=True, is_superuser=name == "superuser")
                self.authenticate(user)
                for path in ("dashboard", "profile", "users", "crops", "inquiries", "orders",
                             "analytics", "support", "reports/summary"):
                    response = self.client.get(f"/api/admin/{path}/")
                    self.assertEqual(response.status_code, 403, path)
                response = self.client.patch(
                    f"/api/admin/users/{target.pk}/status/", {"is_active": False}, format="json",
                )
                self.assertEqual(response.status_code, 403)
                target.refresh_from_db()
                self.assertTrue(target.is_active)

    def test_primary_email_requires_staff_admin_role_and_profile(self):
        user = self.make_user("admin", role="admin")
        self.authenticate(user)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        user.is_staff = True
        user.save(update_fields=["is_staff"])
        for role in ("farmer", "buyer"):
            user.profile.role = role
            user.profile.save(update_fields=["role"])
            self.assertEqual(self.client.get(self.url).status_code, 403)
        user.profile.delete()
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_suspended_primary_cannot_use_an_existing_token(self):
        admin = self.make_user("admin", role="admin", is_staff=True)
        self.authenticate(admin)
        admin.is_active = False
        admin.save(update_fields=["is_active"])
        self.assertEqual(self.client.get(self.url).status_code, 401)

    def test_lost_verification_blocks_an_existing_access_token(self):
        admin = self.make_user("admin", role="admin", is_staff=True)
        self.authenticate(admin)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        admin.profile.is_email_verified = False
        admin.profile.save(update_fields=["is_email_verified"])
        self.assertEqual(self.client.get(self.url).status_code, 403)


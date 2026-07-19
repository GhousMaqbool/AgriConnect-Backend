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

    def test_staff_and_superuser_are_allowed(self):
        staff = self.make_user("staff", role="admin", is_staff=True)
        self.authenticate(staff)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        superuser = self.make_user("superuser", role="admin", is_staff=True, is_superuser=True)
        self.authenticate(superuser)
        self.assertEqual(self.client.get(self.url).status_code, 200)


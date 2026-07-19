from .base import AdminAPITestCase


class AdminProfileTests(AdminAPITestCase):
    url = "/api/admin/profile/"

    def setUp(self):
        self.admin = self.make_user("admin", role="admin", is_staff=True)
        self.admin.first_name = "Admin"
        self.admin.last_name = "User"
        self.admin.profile.phone = "+92 300 1234567"
        self.admin.profile.address = "Sahiwal"
        self.admin.save(update_fields=["first_name", "last_name"])
        self.admin.profile.save(update_fields=["phone", "address"])

    def test_get_profile(self):
        self.authenticate(self.admin)
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["id"], self.admin.id)
        self.assertEqual(response.data["role"], "admin")
        self.assertEqual(response.data["phone"], "+92 300 1234567")
        for sensitive in ("password", "reset_otp", "email_otp", "is_staff", "is_superuser"):
            self.assertNotIn(sensitive, response.data)
        self.assertNotIn("profile_image", response.data)

    def test_patch_profile(self):
        self.authenticate(self.admin)
        response = self.client.patch(
            self.url,
            {
                "first_name": "Updated",
                "last_name": "Administrator",
                "phone": "+92-301-7654321",
                "address": "Lahore",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.admin.refresh_from_db()
        self.admin.profile.refresh_from_db()
        self.assertEqual(self.admin.first_name, "Updated")
        self.assertEqual(self.admin.last_name, "Administrator")
        self.assertEqual(self.admin.profile.phone, "+92-301-7654321")
        self.assertEqual(self.admin.profile.address, "Lahore")

    def test_unauthorized_request(self):
        self.assertEqual(self.client.get(self.url).status_code, 401)

    def test_non_admin_is_forbidden(self):
        farmer = self.make_user("farmer", role="farmer", is_staff=False)
        self.authenticate(farmer)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_invalid_phone_is_rejected(self):
        self.authenticate(self.admin)
        response = self.client.patch(
            self.url,
            {"phone": "invalid-phone"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("phone", response.data)

    def test_protected_fields_cannot_be_updated(self):
        self.authenticate(self.admin)
        response = self.client.patch(
            self.url,
            {"username": "new-admin", "role": "farmer"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)

from .base import AdminAPITestCase


class DashboardTests(AdminAPITestCase):
    def setUp(self):
        self.admin = self.make_user("admin", role="admin", is_staff=True)
        self.authenticate(self.admin)

    def test_empty_platform_data_works(self):
        response = self.client.get("/api/admin/dashboard/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["crops"]["total"], 0)
        self.assertEqual(response.data["inquiries"]["total"], 0)

    def test_counts_and_safe_recent_fields(self):
        farmer = self.make_user("farmer")
        buyer = self.make_user("buyer", role="buyer", active=False)
        crop = self.make_crop(farmer, status="draft")
        self.make_inquiry(crop, buyer, status="accepted")
        response = self.client.get("/api/admin/dashboard/")
        self.assertEqual(response.data["users"]["farmers"], 1)
        self.assertEqual(response.data["users"]["buyers"], 1)
        self.assertEqual(response.data["crops"]["draft"], 1)
        self.assertEqual(response.data["inquiries"]["accepted"], 1)
        recent_user = response.data["recent_activity"]["users"][0]
        for sensitive in ("password", "reset_otp", "email_otp", "tokens"):
            self.assertNotIn(sensitive, recent_user)


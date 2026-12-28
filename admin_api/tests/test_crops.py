from .base import AdminAPITestCase


class CropManagementTests(AdminAPITestCase):
    def setUp(self):
        self.admin = self.make_user("admin", role="admin", is_staff=True)
        self.farmer = self.make_user("farmer")
        self.buyer = self.make_user("buyer", role="buyer")
        self.authenticate(self.admin)

    def test_list_detail_search_and_status_filter(self):
        crop = self.make_crop(self.farmer, name="Premium Wheat", status="draft")
        self.assertEqual(self.client.get("/api/admin/crops/?search=Premium").data["count"], 1)
        self.assertEqual(self.client.get("/api/admin/crops/?status=draft").data["count"], 1)
        detail = self.client.get(f"/api/admin/crops/{crop.id}/")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.data["farmer"]["id"], self.farmer.id)

    def test_status_update_and_invalid_status(self):
        crop = self.make_crop(self.farmer)
        url = f"/api/admin/crops/{crop.id}/status/"
        self.assertEqual(self.client.patch(url, {"status": "sold_out"}, format="json").status_code, 400)
        crop.refresh_from_db()
        self.assertEqual(crop.status, "active")
        # A sold-out status is only valid for a zero-stock listing (M-07).
        crop = self.make_crop(self.farmer, name="Empty", status="draft")
        crop.quantity = 0
        crop.save(update_fields=["quantity"])
        response = self.client.patch(f"/api/admin/crops/{crop.id}/status/", {"status": "sold_out"}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "sold_out")
        self.assertEqual(
            self.client.patch(f"/api/admin/crops/{crop.id}/status/", {"status": "approved"}, format="json").status_code,
            400,
        )

    def test_unsafe_and_safe_deletion(self):
        unsafe = self.make_crop(self.farmer, name="Unsafe")
        self.make_inquiry(unsafe, self.buyer)
        response = self.client.delete(f"/api/admin/crops/{unsafe.id}/")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["dependencies"]["inquiries"], 1)
        safe = self.make_crop(self.farmer, name="Safe")
        self.assertEqual(self.client.delete(f"/api/admin/crops/{safe.id}/").status_code, 204)


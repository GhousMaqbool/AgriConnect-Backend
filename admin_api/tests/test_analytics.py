from datetime import timedelta

from django.utils import timezone

from .base import AdminAPITestCase


class AnalyticsAndReportTests(AdminAPITestCase):
    def setUp(self):
        self.admin = self.make_user("admin", role="admin", is_staff=True)
        self.authenticate(self.admin)

    def assert_no_financial_inventions(self, data):
        text = str(data).lower()
        for name in ("revenue", "payment", "profit", "order", "earnings"):
            self.assertNotIn(name, text)

    def test_empty_analytics_and_report(self):
        analytics = self.client.get("/api/admin/analytics/")
        report = self.client.get("/api/admin/reports/summary/")
        self.assertEqual(analytics.status_code, 200)
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.data["accepted_inquiry_rate"], 0)
        self.assertEqual(report.data["average_offered_price"], 0)
        self.assert_no_financial_inventions(analytics.data)
        self.assert_no_financial_inventions(report.data)

    def test_grouped_counts_rates_and_date_filters(self):
        farmer = self.make_user("farmer")
        buyer = self.make_user("buyer", role="buyer")
        crop = self.make_crop(farmer, name="Wheat", status="active")
        self.make_inquiry(crop, buyer, status="accepted")
        self.make_inquiry(crop, buyer, status="completed")
        analytics = self.client.get("/api/admin/analytics/").data
        wheat = next(row for row in analytics["top_listed_crop_names"] if row["name"] == "Wheat")
        self.assertEqual(wheat["count"], 1)
        report = self.client.get("/api/admin/reports/summary/").data
        self.assertEqual(report["accepted_inquiry_rate"], 50.0)
        self.assertEqual(report["completed_inquiry_rate"], 50.0)
        tomorrow = (timezone.now().date() + timedelta(days=1)).isoformat()
        filtered = self.client.get(f"/api/admin/reports/summary/?date_from={tomorrow}").data
        self.assertEqual(filtered["crop_listings"], 0)
        self.assertEqual(filtered["total_inquiries"], 0)

    def test_invalid_report_date_returns_400(self):
        self.assertEqual(self.client.get("/api/admin/reports/summary/?date_from=nope").status_code, 400)

    def test_summary_is_read_only_and_does_not_change_support_tickets(self):
        from support.models import SupportTicket

        ticket = SupportTicket.objects.create(user=self.admin, message="Help requested")
        original = SupportTicket.objects.values().get(pk=ticket.pk)
        url = "/api/admin/reports/summary/"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("user_registrations", response.data)
        self.assertIn("total_inquiries", response.data)
        for field in ("results", "reported_by", "target_type", "target_name", "status"):
            self.assertNotIn(field, response.data)
        for method in (self.client.post, self.client.patch, self.client.delete):
            self.assertEqual(method(url, {"status": "Reviewed"}, format="json").status_code, 405)
        self.assertEqual(SupportTicket.objects.values().get(pk=ticket.pk), original)

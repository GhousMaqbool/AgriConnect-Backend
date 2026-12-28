import json
from datetime import date
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TransactionTestCase

from chat.models import Message
from crops.models import Crop
from notifications_app.models import Notification
from .models import Inquiry, Order, OrderStatusHistory


class OrderAuditTests(TransactionTestCase):
    def audit(self):
        output = StringIO()
        call_command("audit_order_sync", stdout=output)
        return [json.loads(line) for line in output.getvalue().splitlines()]

    def test_empty_database_has_no_inconsistencies(self):
        self.assertEqual(self.audit(), [{"scanned_orders": 0, "flagged_orders": 0}])

    def test_audit_flags_legacy_records_and_leaves_all_values_unchanged(self):
        farmer = User.objects.create(username="farmer")
        buyer = User.objects.create(username="buyer")
        crop = Crop.objects.create(
            farmer=farmer, name="Wheat", quantity=10, price_per_unit=20,
            category="grains", unit="kg", farm_location="Farm",
        )
        inquiry = Inquiry.objects.create(
            crop=crop, farmer=farmer, buyer=buyer, status="accepted",
            quantity_requested=2, offered_price=20, delivery_date=date(2027, 1, 15),
        )
        order = Order.objects.create(
            inquiry=inquiry, crop=crop, farmer=farmer, buyer=buyer,
            status="completed", quantity=2, price_per_unit=20, total_price=40,
        )
        models = (Crop, Inquiry, Order, OrderStatusHistory, Notification, Message)
        before = [list(model.objects.order_by("pk").values()) for model in models]
        report = self.audit()
        self.assertEqual(report, [{
            "order_id": order.pk, "inquiry_id": inquiry.pk,
            "issues": ["inquiry_status_mismatch", "missing_order_delivery_date",
                       "terminal_history_count_mismatch"],
        }, {"scanned_orders": 1, "flagged_orders": 1}])
        self.assertEqual([list(model.objects.order_by("pk").values()) for model in models], before)

        # Exercise the valid cancellation rule and a conflicting date separately.
        order.status = "cancelled"
        order.delivery_date = inquiry.delivery_date
        order.save()
        OrderStatusHistory.objects.create(order=order, status="cancelled", changed_by=buyer)
        self.assertEqual(self.audit(), [{"scanned_orders": 1, "flagged_orders": 0}])
        order.delivery_date = date(2027, 2, 1)
        order.buyer = farmer
        order.save()
        self.assertEqual(self.audit()[0]["issues"], [
            "linked_parties_or_crop_mismatch", "delivery_date_difference_requires_review",
        ])

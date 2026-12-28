import json

from django.core.management.base import BaseCommand
from django.db import connections, transaction

from inquiries.models import Order


class Command(BaseCommand):
    help = "Read-only M-06 audit. Prints order/inquiry IDs and issues as JSON lines."

    def add_arguments(self, parser):
        parser.add_argument("--database", default="default")

    def handle(self, *args, **options):
        alias = options["database"]
        count = 0
        scanned = 0
        with transaction.atomic(using=alias):
            if connections[alias].vendor == "postgresql":
                with connections[alias].cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            orders = Order.objects.using(alias).select_related("inquiry").prefetch_related("history")
            for order in orders.iterator(chunk_size=500):
                scanned += 1
                inquiry = order.inquiry
                issues = []
                if any(getattr(order, key) != getattr(inquiry, key) for key in (
                    "crop_id", "buyer_id", "farmer_id",
                )):
                    issues.append("linked_parties_or_crop_mismatch")
                expected = "completed" if order.status == "completed" else "accepted"
                if inquiry.status != expected:
                    issues.append("inquiry_status_mismatch")
                if order.delivery_date != inquiry.delivery_date:
                    issues.append("missing_order_delivery_date" if order.delivery_date is None
                                  else "delivery_date_difference_requires_review")
                if order.status in ("completed", "cancelled"):
                    terminal_count = sum(row.status == order.status for row in order.history.all())
                    if terminal_count != 1:
                        issues.append("terminal_history_count_mismatch")
                if issues:
                    count += 1
                    self.stdout.write(json.dumps({
                        "order_id": order.pk, "inquiry_id": inquiry.pk, "issues": issues,
                    }))
        self.stdout.write(json.dumps({"scanned_orders": scanned, "flagged_orders": count}))

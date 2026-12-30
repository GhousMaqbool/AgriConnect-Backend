# Farmer Sales Summary

`GET /api/farmer/sales-summary/?months=6` is read-only and requires an authenticated,
active user with `profile.role == "farmer"`. Anonymous requests return 401; other
roles or missing profiles return 403. It does not change the dashboard endpoint.

`months` must be an integer 1–12 (default 6). Invalid values, including blank,
fractional and out-of-range values, return 400:
`{"months": ["Must be an integer between 1 and 12."]}`.

The response contains exactly:

```json
{
  "currency": "PKR",
  "totals": {
    "completed_sales_value": 0.0,
    "completed_orders": 0,
    "active_orders": 0,
    "cancelled_orders": 0,
    "average_order_value": 0.0
  },
  "this_month": {"value": 0.0, "orders": 0},
  "last_month": {"value": 0.0, "orders": 0},
  "monthly": [{"month": "2027-01", "value": 0.0, "orders": 0}],
  "top_crops": []
}
```

All figures are scoped to the requesting farmer. Totals and top crops are lifetime
figures; `months` affects only the monthly window, which includes the current month
and preceding months in chronological order, filling missing months with zero.
`this_month` and `last_month` are always provided, even when `months=1`.

Completed sales value is the sum of `Order.total_price` where the current status is
`completed`. This is a Cash on Delivery order-value metric, **not confirmed payment,
cash received, profit, or net revenue**. No payment confirmation exists in this
calculation. Active orders are `confirmed`, `ready`, or `delivered`. Cancelled orders
are counted separately and never contribute sales or quantities. The average is
completed sales value divided by completed order count, or zero when there are none.
Money is returned as JSON numbers rounded to two decimal places, not strings;
counts are integers and quantities are numbers.

Monthly attribution uses the earliest `OrderStatusHistory` row with status
`completed`, grouped with `TruncMonth(..., tzinfo=Asia/Karachi)`. Duplicate completion
history cannot double-count orders. Order creation/update dates are not used as
substitutes. Completed orders missing completion history count in lifetime totals
and top crops but are excluded from all month-based figures. Future history dates
outside the window are excluded from monthly figures. No historical records are
repaired and no `completed_at` field is added.

`top_crops` contains up to five entries ordered by completed value descending, with
crop ID as a tie-breaker. Each entry has `crop_id`, `name`, `value`, `orders`, and
`quantity_by_unit`, e.g. `{"kg": 12.5}`. Crops with the same name remain separate IDs;
quantities are never combined across crops/units. The existing schema stores the
unit/name on Crop, not on Order, so historical unit/name changes cannot be reconstructed.
Current crop metadata is used. Missing metadata returns `name: "Unavailable crop"`
and `quantity_by_unit: {"unknown": ...}`. Normal crop deletion cascades to orders;
this endpoint cannot recover already deleted history or sales. Existing deletion
protections are unchanged.

Four bulk queries compute totals, monthly aggregates, top crops, and crop metadata
(fewer when no top crops exist), plus authentication/profile queries. There are no
per-order queries. These separate read queries are not a point-in-time snapshot;
concurrent order changes may become visible between them. Very large JSON monetary
numbers may be subject to client floating-point precision limits.

No migration, completion-flow change, or production-data update is required.

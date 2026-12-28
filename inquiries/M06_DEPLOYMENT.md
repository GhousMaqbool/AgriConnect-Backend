# M-06 order and inquiry synchronization

Acceptance copies the inquiry delivery date into the new order. Completion
locks the order then the inquiry, validates the parties and current states,
and saves both statuses, one history event and one notification atomically.
Repeated completion returns 400. Concurrent completion allows one success.
Cancellation keeps the inquiry accepted and restores reserved stock once.

## API contract

- PATCH /api/inquiries/{id}/accept/ returns 200 with message and data containing
  the serialized inquiry, including delivery_date and order_id.
- GET /api/orders/ returns an array of orders.
- GET /api/orders/{id}/, PATCH /api/orders/{id}/status/ with status and optional
  note, and POST /api/orders/{id}/cancel/ with reason return a flat order object.
- Order fields include id, status, quantity, price_per_unit, total_price,
  delivery_address, delivery_date, payment_method, crop, buyer, farmer,
  inquiry_id, inquiry_status, created_at and history.
- delivery_date is YYYY-MM-DD or null. Completed orders return
  inquiry_status=completed. Cancelled orders retain inquiry_status=accepted.
- Invalid transitions and repeated requests return 400 with error. Wrong roles
  return 403, unrelated parties return 404, and unauthenticated requests return 401.

## Historical audit and backfill

Run the read-only audit against a restored snapshot before reviewing production
records. No automatic backfill is included.

```sh
python3 manage.py audit_order_sync --database default
```

The command reports IDs and issue codes, without personal information. On
PostgreSQL it uses a consistent read-only snapshot. Flagged records require
review, particularly because inquiry dates may have changed after acceptance.

1. Preserve a backup and export the flagged IDs with their original values.
2. Verify crop, buyer and farmer agreement and check order history and supporting
   records. Resolve party mismatches, rejected/pending inquiries and conflicting
   dates separately. Do not infer a delivery date from an unverified source.
3. For individually approved completed orders with accepted inquiries, lock the
   order then the inquiry in transaction.atomic(), recheck both states and
   parties, and update only the inquiry status to completed.
4. For individually approved null order dates, copy the independently verified
   delivery date. Preserve non-null dates unless a separate correction is approved.
5. Record before/after values in an administrative audit. Do not replay completion
   or cancellation endpoints, restore stock, resend messages/notifications, remove
   history, or fabricate historical completion events.
6. Rerun the audit and compare counts and business records. Repeating an approved
   backfill must leave already corrected rows unchanged.

No schema migration is added by this M-06 follow-up. Deploy the existing backend
M-06 contract before the Flutter client. Apply other pending migrations under
their own deployment instructions. Physical-device and live-server checks remain
separate from the isolated automated tests.

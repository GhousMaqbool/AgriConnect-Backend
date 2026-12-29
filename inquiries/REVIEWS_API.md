# Order reviews

All paths below have the existing `/api` prefix and require authentication.

| Method and path | Request | Success |
| --- | --- | --- |
| `POST /api/orders/<order_id>/review/` | `{"rating": 5, "comment": "Great produce"}` | 201, review object |
| `GET /api/orders/<order_id>/review/` | None | 200, review object; order participants only |
| `PATCH /api/reviews/<review_id>/` | `rating` and/or `comment` | 200, updated review; author only |
| `POST /api/reviews/<review_id>/reply/` | `{"farmer_reply": "Thank you"}` | 200, updated review; reviewed farmer only |
| `GET /api/farmers/<farmer_user_id>/reviews/` | Optional `page`, `page_size` | 200, paginated visible reviews and rating summary |
| `PATCH /api/admin/reviews/<review_id>/hide/` | `{"is_hidden": true}` (false restores visibility) | 200, updated review; existing `IsStaffAdmin` policy |

Review object fields: `id`, `order`, `buyer`, `farmer` (integer IDs), `rating`
(integer 1–5), `comment`, `farmer_reply` (strings), `is_hidden` (boolean),
`created_at`, `updated_at` (ISO timestamps). Comment is optional, defaults to an
empty string, and has a 500-character limit. Empty reply clears an existing reply.
Only rating/comment are buyer-writable; identity, order, moderation, reply and
timestamps cannot be overwritten through buyer input.

Creating/editing requires an active, verified buyer without staff/superuser flags;
replying requires an active, verified farmer without those flags. These checks reuse
the existing session policy. Creation requires the authenticated buyer's completed
order. Other owners' objects return 404; wrong roles return 403; unauthenticated
requests return 401. Missing reviews return 404.

Validation failures return 400 with field errors. Non-completed orders return
`{"error": "Only completed orders can be reviewed."}`. Duplicate submissions,
including concurrent requests, return 400 with
`{"error": "This order already has a review."}`.

The list returns `count`, `next`, `previous`, `results`, `avg_rating`, and
`rating_count`. Page size defaults to 20 and is capped at 100. Summary values cover
all visible reviews for the farmer, not only the page. No visible reviews means
`avg_rating: null` and `rating_count: 0`. Hidden reviews remain accessible to their
order participants so authors can edit and farmers can reply, but edits never
remove moderation. Hidden reviews are excluded from the farmer list and all rating
summaries.

The same two read-only summary fields are added to `/api/profile/` and the shared
crop serializer (crop detail/list, marketplace, favourites, create/update responses).
Crop ratings summarize the farmer across completed orders, not just that crop.
Query annotations/subqueries calculate summaries without per-row lookups.

Review creation locks the order and creates the review and farmer notification in
one transaction. The one-to-one constraint is the final duplicate guard. Notifications
use the existing `system` type, title `New Order Review`, and `related_id` equal to
the order ID. Edits, replies, and moderation use review row locks and send no new
notifications. Existing order status/history, stock and inquiry workflows are unchanged.

## Deployment

`inquiries/migrations/0005_order_reviews.py` creates `inquiries_review`, its foreign
keys, unique order relationship and 1–5 rating check. No existing records are rewritten
and no backfill is required. Relationships follow the existing order/user cascade
pattern; existing crop-history deletion protections remain in place.

Before deployment, back up the target database, verify its migration history and
schema, and review `python3 manage.py migrate --plan`. If earlier migrations are
unexpectedly pending or fake-applied, resolve that separately; do not use `--fake`.
Rehearse the migration on an isolated restore. Apply the new migration before serving
the new code because profile/crop queries now refer to the review table:

```sh
python3 manage.py migrate inquiries 0005_order_reviews
python3 manage.py check
```

Do not reverse this migration after collecting reviews unless their data has been
preserved: reversing it drops the new table. This change does not deploy the backend,
run production migrations, or add Flutter review screens.

Regression command (only with an explicitly isolated PostgreSQL configuration):

```sh
python3 manage.py test inquiries crops accounts admin_api --noinput
```

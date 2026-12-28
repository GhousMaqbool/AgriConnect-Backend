# M-17 buyer favourites

All endpoints require a Bearer access token belonging to an active, verified
buyer. Staff, superusers, farmers, administrators, missing-profile accounts,
and accounts denied by the existing primary-admin/session policy cannot use
these endpoints. Ownership always comes from the authenticated user.

## Contract

- `GET /api/crops/favourites/?page=1` returns 200 with
  `{count, next, previous, results}`. Pages contain at most 50 rows, newest
  favourite first. Each result is `{id, crop, created_at}`. `id` is the
  favourite's integer ID, `created_at` is an ISO-8601 timestamp, and `crop`
  uses the existing `CropSerializer` contract without changes.
- `POST /api/crops/favourites/` accepts JSON `{"crop_id": 123}`. No other
  fields are accepted. Returns the same `{id, crop, created_at}` object with
  201 for a new favourite or 200 for an existing favourite. Repetition does
  not change its timestamp. Only active marketplace crops can be added.
- `DELETE /api/crops/favourites/123/` removes the caller's favourite for
  **crop ID 123**, not favourite ID 123. Returns 204 with an empty body,
  including when the crop/favourite is absent. It never removes another
  buyer's favourite or deletes the crop.

Errors use DRF's existing JSON conventions: 400 field validation errors,
401 invalid/missing authentication or inactive accounts, 403 ineligible
accounts, and 404 for unknown/non-active crops on POST or invalid pages on
GET. There is no account selector or cross-buyer listing endpoint.

`crop` fields: `id`, `farmer`, `farmer_name`, `name`, `category`, `description`,
`quantity`, `unit`, `price_per_unit`, `farm_location`, `estimated_harvest_date`,
`image`, `image_url`, `status`, `is_organic`, `is_delivery_available`,
`is_premium_grade`, `created_at`, `updated_at`. Existing decimal, date and
image serialization is preserved.

## Lifecycle and concurrency

The database enforces one row per buyer/crop. Atomic add/remove operations
lock the crop, coordinating with existing crop update/deletion locks.
Concurrent adds return one 201 and one 200 for the same record.

Previously saved sold-out crops stay visible. Draft crops are hidden from
listing but their bookmarks remain stored and can still be removed. If a
crop becomes active again, its saved bookmark becomes visible again. Normal
crop deletion cascades only to these new bookmarks. Existing M-02 inquiry
and order history protection is unchanged. Removing a favourite changes no
crop, inquiry, order, message, status history or notification.

## Deployment

Apply `crops/0003_favourite_crop.py` with `python3 manage.py migrate` through
the normal backed-up deployment process before exposing the APIs. It creates
an empty favourites table, foreign keys and the unique constraint; it does
not backfill or rewrite existing records. Review any previously pending
migrations separately, especially existing M-07/M-14 audit requirements.

No new environment variables are required. Flutter integration is outside
M-17's backend-only scope; no local Flutter favourites are imported.
Rolling back this migration drops persisted favourites, so export them first
if rollback becomes necessary. No production data was read or modified for
implementation or testing.

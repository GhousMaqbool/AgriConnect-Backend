# Farmer Public Profile API

Both endpoints use the existing `/api` prefix and require JWT authentication:
`Authorization: Bearer <access_token>`. Any authenticated role can read them;
existing authentication/session policy remains unchanged.

`<id>` is **`auth.User.id`**, exactly the same identifier as the existing
`GET /api/farmers/<id>/reviews/` endpoint and the crop serializer's `farmer` field.
It is not `UserProfile.id`. The reviews route and its behavior are unchanged;
use it for the paginated reviews rather than expecting reviews embedded here.

## GET /api/farmers/<id>/

Returns HTTP 200 with exactly these nine fields, without a wrapper:

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | integer | Farmer user ID. |
| `display_name` | string | Trimmed account first/last name. `Farmer` when no name is set; private login usernames are not used as a fallback. |
| `profile_photo_url` | string or null | Profile image URL, absolute using request context for relative storage URLs. Null when no image exists. |
| `location` | string or null | Canonical city only when the entire trimmed profile address case-insensitively matches the existing Pakistan city selector's allowlist. Full addresses, unknown text and missing values return null. |
| `member_since` | ISO 8601 datetime | Account `date_joined`, not profile creation or last-login time. |
| `avg_rating` | number or null | Average of all the farmer's visible reviews (`is_hidden=False`). Null when no visible reviews exist. |
| `rating_count` | integer | Number of visible reviews, zero when absent. |
| `active_listings_count` | integer | Farmer's crops with `status=active` and `quantity > 0`. |
| `completed_orders_count` | integer | Farmer's orders with `status=completed`, including orders without reviews and historical orders for sold-out crops. |

The dedicated read-only serializer explicitly declares this allowlist. It does
not reuse `UserProfileSerializer`, expose nested user/profile records, or return
email, phone, full private address, usernames, roles, passwords, verification
state, OTPs, token information or other private profile fields.

### Location privacy

The existing profile schema has no separate city/public-location field. This
implementation does not infer a city from a full address or treat a crop's farm
address as a public profile location. For example, `" multan "` becomes
`"Multan"`, while `"House 42, Private Street, Multan"` and
`"Multan Road, Lahore"` produce null. The canonical city names in
`accounts/public_locations.py` match the current Flutter `PakistanCities`
selector. New/unsupported cities remain null until explicitly added to this
allowlist. A dedicated public-city field can be added separately if broader
coverage is needed; this read-only feature changes no stored addresses.

## GET /api/farmers/<id>/crops/

Returns HTTP 200 using the marketplace pagination envelope:

```json
{
  "count": 0,
  "next": null,
  "previous": null,
  "results": []
}
```

For nonempty results, each item uses the unchanged shared `CropSerializer`,
including `farmer`, `farmer_name`, crop listing fields, `avg_rating` and
`rating_count`. Only this farmer's active positive-stock crops are returned.
Draft, sold-out and zero-stock crops cannot be exposed via query parameters.
The per-crop summaries cover the farmer's visible reviews, not just that crop.
The existing public listing `farm_location` is unchanged; private
`UserProfile.address` is never added to crop objects.

Supported query parameters:

| Parameter | Behavior |
| --- | --- |
| `page` | Positive integer, default 1. |
| `page_size` | Positive integer, default 20, capped at 50. |

Uses the marketplace's parameter validation and pagination implementation.
Ordering is newest first (`-created_at`, `-id`), with the ID tie-breaker giving
stable ordering for equal timestamps. `next`/`previous` are absolute links or
null at the boundary. An empty first page succeeds with count zero. Unknown
parameters are ignored; this endpoint does not introduce a second marketplace
filter/sort contract. Concurrent listing changes may shift page boundaries,
as with marketplace page-number pagination.

## Errors and read-only behavior

| HTTP status | Condition / response |
| --- | --- |
| 400 | Invalid `page`/`page_size`: DRF field-error object, e.g. `{"page": ["Ensure this value is greater than or equal to 1."]}`. |
| 401 | Missing/invalid/expired credentials, or authentication rejecting a suspended caller. Existing JWT/DRF error format. |
| 404 | Farmer user missing, no farmer profile, wrong target role, `is_active=False` (the suspension mechanism), or staff/superuser target even with a stale farmer role. Standard `detail` error. |
| 404 | Valid positive page beyond available pages: `{"detail": "Invalid page."}`. |
| 405 | POST/PUT/PATCH/DELETE are not supported. GET, HEAD and OPTIONS are the only allowed methods. |

An authenticated buyer/admin **caller** is permitted; a buyer/admin **target**
is not a public farmer. Target eligibility is checked before crop pagination.

## Implementation and database requirements

Changed files:

- `accounts/public_farmer.py`: dedicated serializer, eligible farmer lookup,
  aggregate annotations and the two read-only views.
- `accounts/public_locations.py`: canonical city allowlist and exact-match
  public location mapping.
- `accounts/urls.py`: two routes; existing reviews route is reused unchanged.
- `accounts/test_public_farmer.py`: privacy, role, authentication, visibility,
  aggregation, pagination, read-only and query-count regressions.
- `FARMER_PROFILE_API.md`: this contract and verification report.

Visible ratings reuse `inquiries.ratings.with_farmer_ratings`. Counts use
correlated aggregate subqueries, avoiding multiplication between crops, orders
and reviews. The profile joins its profile record in the same query. Crops reuse
`marketplace_queryset` and its `select_related('farmer')` loading.

No new model fields, dependencies, settings changes or migrations are required.
The deployment must already have the existing crop/order/review schema and
migration history genuinely applied. This task did not deploy code, run
production migrations, change production data or modify Flutter.

## Verification

Executed against a freshly initialized, socket-only PostgreSQL 17 cluster in a
unique `/private/tmp/agri-public-pg.*` directory. `DATABASE_URL` was explicitly
empty, all `DB_*` values targeted that cluster, and isolated settings asserted
the temporary database socket path. Django created/destroyed `test_postgres`;
the cluster was stopped on completion. Tests used in-memory media/email storage
and fast test-only password hashing. External API keys were disabled. Market
Intelligence was enabled only in the isolated test environment so full test
discovery included that optional app; its code was not changed.

Commands executed with that isolated configuration:

```sh
python3 manage.py check
python3 manage.py makemigrations --check --dry-run
python3 manage.py test accounts.test_public_farmer --noinput --verbosity 2
python3 manage.py test --noinput --verbosity 1
```

Results:

- System check: no issues.
- Migration consistency: no changes detected.
- New endpoint suite: **13/13 passed**.
- Full discovery: **275 tests; 273 passed, 2 errors**. Existing
  `GeminiAdapterSmokeTest.test_simple_generation` and
  `LLMServiceSmokeTest.test_chat` require a live Gemini API key and errored in
  setup because it was deliberately unset. They did not verify live Gemini.
  No unrelated tests/code were changed to hide those failures.
- Query counts excluding fixed authentication queries: profile **1**, crop list
  **3** (farmer lookup, count, page), unchanged as listings/orders/reviews grew.
- New tests cover real JWT authentication for farmer/buyer/admin callers, 401
  without usable credentials, suspended callers, invalid targets, strict field
  allowlisting/private-value absence, safe location handling, photo URLs,
  hidden review exclusion, completed orders with/without reviews, zero summaries,
  crop serializer parity, visibility, pagination/cap/ties, rejected writes, and
  fixed SQL query counts.
- `git diff --check`: passed.

Live deployment/API, external services and production schema were not tested.
The new endpoints are locally regression-verified; the entire suite is not
fully green because of the two external Gemini smoke-test dependencies above.

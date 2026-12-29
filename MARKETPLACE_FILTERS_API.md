# Marketplace filters and pagination

`GET /api/crops/marketplace/` retains the existing authentication requirements and
per-crop `CropSerializer` fields. It always restricts results to `status=active`
and `quantity > 0`. Draft and sold-out crops are never returned.

## Query parameters

All filters combine with AND. Omit optional filters to leave that dimension unrestricted.

| Parameter | Behavior |
| --- | --- |
| `search` | Case-insensitive substring in crop name, description, or farmer first name, last name, or username. Maximum 255 characters. |
| `category` | Case-insensitive exact category match (for example, `grains` or `vegetables`). Maximum 30 characters. |
| `city` | Case-insensitive contains match against the existing crop `farm_location` field. `Multan` matches `Multan`, `multan`, and `Gulgasht, Multan, Punjab, Pakistan`. Surrounding whitespace is stripped; empty values are ignored. Maximum 100 characters after trimming; longer values return 400 with a `city` field error. |
| `min_price`, `max_price` | Inclusive price-per-unit bounds. Nonnegative decimal values, at most two decimal places and eight integer digits, matching crop price storage. |
| `harvest_from`, `harvest_to` | Inclusive bounds on `estimated_harvest_date`, using ISO dates such as `2027-06-01`. Crops without a harvest date are excluded when a date bound is supplied. |
| `min_rating` | Finite number between 1 and 5, including fractional thresholds such as `4.5`. Matches the farmer's average across all **visible** reviews, not only reviews for the crop. Farmers with no visible reviews are excluded. |
| `in_stock` | `true`/`1` or `false`/`0`, case-insensitive. The positive-stock restriction is mandatory: true retains eligible crops; false returns an empty result. It never exposes sold-out or draft crops. |
| `ordering` | Exactly one of `price`, `-price`, `-created_at`, `-rating`, `-harvest_date`. Default: `-created_at`. |
| `page` | Positive integer, default 1. |
| `page_size` | Positive integer, default 20, capped at 50. Larger values return at most 50 items. |

Text filters trim surrounding whitespace. Blank `search`, `category`, and `city`
are treated as omitted. Blank numeric/date/boolean/ordering/pagination parameters
are invalid. Unknown parameters do not change the visibility restriction.

City matching does not parse addresses or identify administrative boundaries.
A street named after a city can also match (for example, `Multan Road, Lahore`
matches `city=Multan`).

`price` maps to `price_per_unit`, `rating` to the annotated `avg_rating`, and
`harvest_date` to `estimated_harvest_date`. Missing ratings and harvest dates sort
last. Every ordering includes an ID tie-breaker for deterministic pages. Page-number
pagination can still shift if records are inserted/updated between requests.

## Response contract change

The old `{ "message": "...", "data": [...] }` wrapper is replaced by:

```json
{
  "count": 37,
  "next": "https://your-backend.example/api/crops/marketplace/?category=grains&page=2&page_size=20",
  "previous": null,
  "results": []
}
```

The example omits crop objects for brevity. `results` contains the unchanged crop
objects, including `avg_rating` and `rating_count`. `count` is the number matching
all filters, before pagination. `next`/`previous` are absolute links preserving
filters and ordering, or null at the corresponding boundary. No matches on page 1
returns `count: 0`, both links null, and an empty `results` list.

Clients must read `results` instead of `data` and follow pagination. Flutter was
not changed in this backend task; coordinate its update before deploying this
response contract change.

## Errors

HTTP 400 responses use DRF field-error objects, for example:

```json
{"max_price": ["Must be greater than or equal to min_price."]}
```

400 is returned for invalid/nonfinite numbers, negative prices, unsupported price
precision, ratings outside 1–5, invalid dates, reversed price/date ranges, invalid
ordering, invalid booleans, and invalid page/page-size values. A valid positive page
number beyond the available pages returns DRF's 404 `{"detail": "Invalid page."}`.
Unauthenticated requests retain the existing 401 response.

## Queries and migrations

Farmer loading uses `select_related`; visible-review averages/counts reuse the
existing correlated aggregate annotations. Pagination adds a count query; neither
ratings nor farmer serialization issue per-crop queries.

`django-filter` was installed locally (26.1), but was absent from the committed
requirements and settings. This implementation uses the existing DRF serializer
validation and queryset patterns, so it adds no dependency or settings changes.

`crops.0004_marketplace_indexes` and `inquiries.0006_marketplace_indexes` add
partial crop indexes restricted to active, positive-stock rows:
case-insensitive category/location expressions, price plus ID, descending creation
time plus ID, and harvest date. An additional partial review index covers farmer
and rating for visible reviews. No records are rewritten. Substring search has no
new specialized index; no PostgreSQL extension is required.

The existing `crop_market_city_idx` is a partial B-tree on `UPPER(farm_location)`.
It supported the previous case-insensitive equality predicate, but does not provide
an efficient index lookup for the new leading-wildcard contains predicate
(`LIKE '%MULTAN%'`). Other indexes can still narrow combined filters. No index
migration is added, removed, or changed for this city-filter update. See
[PostgreSQL's B-tree pattern-matching guidance](https://www.postgresql.org/docs/18/indexes-types.html#INDEXES-TYPES-BTREE).

Before deployment, back up the target database and review `python3 manage.py migrate
--plan`. Resolve any earlier migration inconsistencies separately; do not fake these
migrations. Rehearse on an isolated restore, then apply the pending crop/review index
migrations and run `python3 manage.py check`. Standard index creation can block table
writes while building, so schedule it appropriately for database size and traffic.
The existing review-table migration must also be genuinely applied before running
code that queries ratings.

Verification commands (test command only with isolated database configuration):

```sh
python3 manage.py check
python3 manage.py makemigrations --check --dry-run
python3 manage.py test crops inquiries accounts admin_api --noinput
```

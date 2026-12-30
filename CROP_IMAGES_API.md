# Crop photos API

`Crop.image` remains the optional cover. Extra photos live in `CropImage`
(`crop`, `image`, `position`, `created_at`); they never duplicate or replace the
cover. Both image fields use the existing default storage, configured as
`cloudinary_storage.storage.MediaCloudinaryStorage`, and the `crops/` upload
folder. Migration `crops/0005_cropimage.py` only creates the extra-photo table.
Existing crops require no data migration.

## Requests

All endpoints require the existing authentication. Only the farmer who owns a
crop can add or delete its photos; another farmer or a buyer receives 404.
Unauthenticated requests receive the normal authentication error (401/403).

| Endpoint | Input | Success |
| --- | --- | --- |
| `POST /api/crops/` | Existing crop fields, optional `image` cover, optional repeated multipart `extra_images` | 201, existing `{message, data}` envelope |
| `POST /api/crops/<id>/images/` | One or more repeated multipart `extra_images` | 201, `{message, data}` containing the updated crop |
| `DELETE /api/crops/<id>/images/<image_id>/` | No body; ID must identify an extra belonging to this crop | 204, empty body |

Example multipart fields for crop creation:

```text
name=Wheat
category=grains
quantity=10
price_per_unit=20
farm_location=Sahiwal
image=<cover.jpg bytes>
extra_images=<side.png bytes>
extra_images=<detail.webp bytes>
```

On the add endpoint, send only the repeated `extra_images` file fields. Files
append in request order, after existing extras. Extras sort by `position`, then
ID; deletion can leave position gaps. Reordering or promoting an extra to the
cover is not provided. The cover cannot be removed via the extra-delete URL.

Existing `PUT`/`PATCH /api/crops/<id>/` behavior for `image` is retained: an
explicit cover upload replaces it, and JSON `image: null` clears it. Omitting
`image` preserves it, including on PUT. Updating other crop fields never removes
or changes any photo. Sending `extra_images` on PUT/PATCH returns 400 with a link
to the add route. `images` is read-only.

## Responses

Full crop representations (create/update/detail, farmer list, marketplace,
public farmer crops, favourites, and admin crop list/detail/status) include:

```json
{
  "image": "https://res.cloudinary.com/example/image/upload/crops/cover",
  "image_url": "https://res.cloudinary.com/example/image/upload/crops/cover",
  "images": [
    {"id": null, "url": "https://res.cloudinary.com/example/image/upload/crops/cover", "is_cover": true},
    {"id": 42, "url": "https://res.cloudinary.com/example/image/upload/crops/extra", "is_cover": false}
  ]
}
```

The existing `image` and `image_url` serialization is unchanged (`image_url`
remains absent from admin serializers, as before). The cover is first, with a
null ID. Each extra has its own integer ID. Without a cover, `image` is null and
`images` contains only extras. Without any photos, `images` is `[]`.
Existing list envelopes and pagination are unchanged. Compact admin summaries
remain compact summaries. List queries prefetch extras in one additional query,
independent of crop/photo count within a page.

## Validation and errors

- At most **5 total photos**, counting the cover if present. A crop without a
  cover can have five extras; adding a cover then requires deleting an extra.
- Each file must be a decodable JPEG, PNG, or WebP, at most **5 MiB
  (5,242,880 bytes)**. An exactly-at-limit valid image is accepted.
- Empty, corrupt, truncated, or unsupported images are rejected. Validation
  inspects image contents and decodes pixels; renaming a GIF to `.png` does not
  bypass validation. Filenames and client-supplied MIME types are not trusted.
- All supplied files and the total count are checked before any upload. A bad
  item rejects the whole batch with 400. Required/empty lists on the add route
  also return 400.
- Validation errors use DRF field errors, e.g.
  `{"extra_images": ["A crop can have at most 5 photos, including the cover."]}`.
  Per-file errors under `extra_images` use zero-based item indices. Cover errors
  are under `image`, e.g. `{"image": ["Image must be at most 5 MB."]}`.
- Unknown crop/extra IDs and extras belonging to a different crop return 404.
- Existing crop deletion history protection remains: inquiry/order history
  prevents farmer crop deletion with 409 and preserves every photo.

Photo additions, cover updates, and extra deletions lock the crop row on
PostgreSQL. Concurrent requests therefore recheck the count after earlier
requests commit. Database writes are transactional. If a later upload, database
write, or response serialization fails, new rows roll back and successfully
uploaded files from that request are deleted using the storage-returned names;
existing photos remain intact. Unexpected provider/database failures retain the
normal server-error behavior, rather than being reported as validation errors.

## Cloudinary deletion and operational limits

Deleting an extra removes its database row transactionally. After commit, the
storage backend deletes its Cloudinary resource and requests CDN invalidation
(`destroy(public_id, invalidate=True, resource_type='image')`). A rolled-back
deletion leaves the row and remote file intact. Cascading crop deletion, including
admin/ORM deletion, also schedules cleanup for every extra. CDN invalidation is
provider-controlled and may not be immediate.

Cover-file lifecycle is unchanged: the farmer crop-delete route deletes the
cover after commit. Explicit cover replacement/clearing and admin/ORM crop
deletion retain the previous cover-file behavior; they do not newly purge old
cover resources.

Cloudinary is not part of the database transaction. Compensating cleanup handles
acknowledged uploads, but cannot guarantee remote cleanup during a process crash,
a lost upload acknowledgement, or a Cloudinary deletion outage. Cleanup exceptions
are logged by `crops.images`; they do not hide the original failure or turn a
committed extra deletion into a failed API response. There is no background retry
queue in this change. Operators must reconcile orphaned resources after such
failures. Storage behavior is tested with local files and mocked Cloudinary API
calls; live Cloudinary uploads/deletions are not exercised by the automated suite.

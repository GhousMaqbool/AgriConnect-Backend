# M-15 password change

POST /api/change-password/ requires a valid Bearer access token for an active,
verified farmer account. JSON fields are current_password and new_password.
Both are required strings, at most 128 characters, with whitespace preserved.
The endpoint checks the current password and applies AUTH_PASSWORD_VALIDATORS
to the new password using the authenticated user. A new password must differ
from the current one. Google-only accounts must first establish a password
through the existing password-reset flow.

Success returns 200 with the message
"Password changed successfully. Please sign in again."
Validation errors return 400 with field-specific lists. Missing/invalid
authentication returns 401. Ineligible roles or accounts return 403. Throttling
returns 429 after five requests per minute per user. No response contains
passwords or new tokens.

Password updates use an atomic transaction and a user row lock. Concurrent
requests using the same old password have one winner. Old reset challenges are
cleared and registered unexpired refresh tokens are blacklisted in that
transaction. Blacklist failure rolls back the credential change. Already issued
access tokens retain the existing 15-minute lifetime. A refresh or login that
was already in flight may complete, so this is not immediate revocation of all
access. The client clears its session and returns to login on success.

Flutter prevents repeated submission while awaiting the response. A transport
failure does not prove the change failed, so its message asks the user to check
the connection and use the new password if the request reached the server.
The endpoint is not automatically retried after a transport failure.

Deploy Django before Flutter. No new schema migration is required, but the
existing SimpleJWT blacklist migrations must be applied. The current LocMemCache
throttle is per process. Use a shared Django cache or gateway limits to enforce
the rate across all production workers. No credentials or personal data were
changed outside isolated test databases during implementation.

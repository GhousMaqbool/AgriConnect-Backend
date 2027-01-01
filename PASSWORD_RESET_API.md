# Password reset API (M-04)

The routes remain `POST /api/forgot-password/`, `POST /api/verify-reset-otp/`,
and `POST /api/reset-password/`. They are public recovery endpoints: no JWT is
required, and an expired/invalid Authorization header does not interfere with
recovery. Use HTTPS. Do not put credentials in URLs or log request/response bodies.

## Exact client-visible changes

| Endpoint | Request change | Success response change |
| --- | --- | --- |
| `/api/forgot-password/` | None: `email` | None: only `message`, with the same generic text below. No OTP, account flag, delivery flag, token, or expiry is returned. |
| `/api/verify-reset-otp/` | Same fields: `email`, `otp`. OTP must now be exactly six ASCII digits. | Adds **`reset_token`** alongside the existing `message`. The OTP is consumed immediately. |
| `/api/reset-password/` | **`reset_token` replaces `otp`**. Keep `email` and `new_password`. | None: only the existing success `message`. |

Old clients that send only `email + otp + new_password` to reset-password now
receive 400 with a required-field error under `reset_token`. An `otp` field
cannot authorize a reset. Clients must hold the token returned by verification
and submit it within 10 minutes. Do not persist or log that token unnecessarily.

New/changed errors: cooldown/hourly limits return 429 with `error` and a
`Retry-After` response header; invalid reset authorization returns
`{"error": "Invalid or expired reset token."}` instead of the old reset-code
error. Weak passwords return validation messages under `new_password`.

## 1. Request a code

```http
POST /api/forgot-password/
Content-Type: application/json

{"email": "farmer@example.com"}
```

For every syntactically valid, non-throttled request, including an unknown,
inactive/suspended, or profileless account, return exactly:

```json
{"message": "If an eligible account exists, a reset code will be sent."}
```

Status is **200**. Delivery failures have the same response. Invalid/missing
email fields still return normal 400 validation errors. Rate-limited requests
return 429 regardless of account existence.

Only an active user with a profile is eligible for email. The short plain-text
email contains a six-digit OTP, says it expires in 10 minutes, and asks the
recipient to ignore it if they did not request a reset. The application uses
Django `send_mail`, after the transaction commits. This is synchronous delivery
through the configured backend, not a background queue. SMTP acceptance is not
proof of inbox delivery. Signup/email-verification retains its existing Brevo
transport.

Codes are generated with `secrets.randbelow(1_000_000)` and zero-padded to six
digits. Only an HMAC-SHA256 digest is stored, bound to the normalized email and
the Django secret key. Neither plaintext OTPs nor reset tokens are persisted.
The active challenge expires exactly 10 minutes after issue. Every accepted new
code request replaces the previous OTP and invalidates any pending reset token.
Rejected/throttled requests preserve the current challenge.

## 2. Verify the code

```http
POST /api/verify-reset-otp/
Content-Type: application/json

{"email": "farmer@example.com", "otp": "012345"}
```

Success, **200**:

```json
{"message": "OTP verified successfully", "reset_token": "<opaque single-use token>"}
```

The token is generated using `secrets.token_urlsafe(32)`, is valid for **10 minutes
from verification**, and is stored only as a digest bound to the email and current
password. Verification consumes the OTP, so repeating the same successful OTP
request cannot obtain another token. If the token response is lost, request a new
OTP after the cooldown.

Each incorrect six-digit code increments the challenge's attempt counter. The
**fifth wrong attempt invalidates the OTP**; the correct code cannot revive it.
All wrong, expired, consumed, and unknown-account codes return **400**:

```json
{"error": "Invalid or expired reset code."}
```

Malformed OTP fields return standard 400 field errors. An accepted resend starts
a fresh five-attempt challenge, subject to the request limits below.

## 3. Set the new password

```http
POST /api/reset-password/
Content-Type: application/json

{"email": "farmer@example.com", "reset_token": "<token from verification>", "new_password": "<new password>"}
```

Success, **200**:

```json
{"message": "Password reset successfully"}
```

The email must match the token's account, and that account must still be active.
Wrong, expired, consumed, or password-invalidated tokens return 400 with
`{"error": "Invalid or expired reset token."}`. Missing fields return standard
DRF field errors. Passwords preserve intentional leading/trailing spaces and are
limited to 128 characters. Django's configured password validators enforce
minimum length, common-password, numeric-only, and account-similarity checks.
Validation failure does not consume an otherwise valid token.

A successful reset changes the password, clears all reset state, and blacklists
**all outstanding refresh tokens belonging to that user**. Other users' tokens
are unaffected. Password update, token consumption, and blacklisting share one
database transaction; failure rolls them back together. Concurrent reset requests
can use a token only once. The existing authenticated password-change endpoint
also clears pending reset tokens.

Existing access JWTs retain the project's current behavior: they are not refresh
tokens and remain usable until their existing expiry (currently 15 minutes).
No JWT settings or session rules were changed for this task.

## Rate limits and errors

Email addresses are trimmed and lowercased. Rate counters apply equally to active,
inactive, and unknown addresses and are persisted in the database across workers.

- **60 seconds between accepted OTP requests for the same email**, even from
  different IPs.
- **At most five accepted OTP requests in a rolling 60-minute window per email
  and per IP**. Changing email cannot evade the IP budget; changing IP cannot
  evade the email budget. A failed email send still consumes a request.
- Existing additional verification/reset abuse limits remain: **20 calls per
  email and 100 per IP per one-hour counter window**, shared by those two routes.
  Malformed payloads rejected by serializers do not consume these counters.
- Blocked requests do not extend the window or consume another send allowance.

429 examples:

```json
{"error": "Please wait 60 seconds between reset code requests."}
```

```json
{"error": "Too many reset code requests. Please try again later."}
```

Verify/reset throttling uses `{"error": "Too many reset attempts. Please try again later."}`.
The `Retry-After` header gives the remaining wait, rounded up in seconds. Account
existence is never included in any response. Rows store keyed email/IP digests,
not raw email/IP values.

IP identification reuses `accounts.throttling.client_ip`. With the default
`AUTH_TRUSTED_PROXY_HOPS=0`, client-supplied forwarding headers are ignored and
`REMOTE_ADDR` is used. Only configure a nonzero value after verifying the trusted
proxy chain and preventing direct access that bypasses it; otherwise the proxy
may cause clients to share a budget or permit spoofed identities.

## Email configuration

Configure these process environment variables for SMTP delivery:

| Variable | Meaning/default |
| --- | --- |
| `EMAIL_HOST` | SMTP hostname; default empty |
| `EMAIL_PORT` | SMTP port; default `587` |
| `EMAIL_USE_TLS` | STARTTLS boolean; default `True` |
| `EMAIL_HOST_USER` | SMTP username; default empty (for an unauthenticated relay) |
| `EMAIL_HOST_PASSWORD` | SMTP password; default empty; never logged |
| `DEFAULT_FROM_EMAIL` | Verified/allowed sender address; existing default empty |
| `EMAIL_TIMEOUT` | Existing connection timeout; default `10` seconds |

With a nonempty host and sender, `EMAIL_BACKEND` selects Django's SMTP backend.
Without them, it selects `accounts.email_backend.RedactedConsoleEmailBackend`,
a Django console-backend subclass. It prints only a generic redacted notice and
**does not deliver mail or print OTPs**. This deliberate redaction satisfies the
no-secret-logging rule; Django's standard console backend would print the entire
email. Configure SMTP to receive usable reset codes. Tests select Django's
in-memory backend and assert messages in `django.core.mail.outbox`.

No OTP, reset token, SMTP password, provider response, recipient address, or
exception traceback is included in reset delivery logs. Delivery failures produce
only a static diagnostic. The application also marks recovery POST parameters and
local variables as sensitive for Django's production error reports. Keep the
Django `SECRET_KEY` stable and secret; changing it invalidates stored challenges
and keyed throttle identities.

## Migration and deployment

Apply `accounts/0009_password_reset_tokens.py` using the normal migration process.
It adds reset-token hash/expiry and OTP-attempt fields plus bounded request
history for rolling limits. It **invalidates existing in-progress reset OTPs and
legacy verified flags**. Users must request a fresh code after deployment.
Existing accounts, passwords, email-verification state, and JWT records are
preserved; there is no account deletion or password rewrite.

Old rate counters lack accurate request timestamps and IP send totals. The data
migration conservatively carries up to five recent legacy requests into the new
rolling window for one further hour. Some users may therefore see a temporary
429 after deployment. Expired legacy counters start with an empty send history.
Reversing the migration does not restore consumed/invalidated challenges.

Deploy the backend migration and updated token-based client flow together.
No Flutter files, production database, SMTP service, or deployment are modified
by this change.

Implementation references: [Django email backends](https://docs.djangoproject.com/en/5.2/topics/email/),
[Django password validation](https://docs.djangoproject.com/en/5.2/topics/auth/passwords/#password-validation),
and [Simple JWT blacklist models](https://django-rest-framework-simplejwt.readthedocs.io/en/stable/blacklist_app.html).

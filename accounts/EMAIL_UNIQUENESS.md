# M-14 deployment

Email identity is case-insensitive for the whole address, matching existing
password and Google login. Signup trims surrounding whitespace and lowercases
addresses. Dot and plus-address aliases remain distinct. Blank emails remain
allowed for existing Django accounts without an email login.

Migration 0007 enforces a partial unique LOWER(email) index and disallows
surrounding whitespace on auth_user. It changes no account rows, credentials,
verification flags or transaction history. It uses PostgreSQL and is a
database-only migration because auth.User belongs to Django's auth application.
Do not replace AUTH_USER_MODEL or edit Django's installed migrations.

Before deployment, run the read-only command against a restored production
snapshot, then the intended deployment database under normal operator access.

```sh
python3 manage.py audit_account_emails
python3 manage.py migrate
```

The audit outputs conflicting account IDs, without email addresses. Review
ownership, credentials, admin status and linked history before making any
separately approved correction. Do not automatically delete, merge or rename
accounts. Whitespace-padded emails also require explicit review. Rerun the audit
after corrections. The migration aborts atomically if conflicts remain.

Schedule a maintenance window. The migration holds a write-blocking table lock
while auditing and building the index, so lock duration depends on table size.
Test its duration on a representative snapshot first. No production database
was audited or modified during implementation.

Deploy backend before the client. No Flutter contract change is needed.
Rolling back 0007 removes only these constraints and allows duplicates again.

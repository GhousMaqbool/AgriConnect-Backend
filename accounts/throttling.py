"""Login-only, atomic counters shared by every worker through PostgreSQL."""

from datetime import timedelta
from ipaddress import ip_address

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac
from rest_framework.throttling import BaseThrottle

from .models import LoginRateLimit


def client_ip(request):
    hops = settings.AUTH_TRUSTED_PROXY_HOPS
    if hops < 0:
        raise ImproperlyConfigured("AUTH_TRUSTED_PROXY_HOPS must not be negative")
    address = request.META.get("REMOTE_ADDR") or "unknown"
    if hops:
        # Only opt in behind a verified, fixed chain that appends/overwrites
        # X-Forwarded-For and cannot be bypassed to reach Django directly.
        chain = request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")
        if len(chain) >= hops:
            address = chain[-hops].strip()
    try:
        return str(ip_address(address))
    except ValueError:
        return request.META.get("REMOTE_ADDR") or "unknown"


class LoginThrottle(BaseThrottle):
    include_account = True

    def allow_request(self, request, view):
        identities = [("ip", client_ip(request))]
        email = request.data.get("email") if isinstance(request.data, dict) else None
        if self.include_account and isinstance(email, str) and email.strip():
            identities.append(("account", email.strip().casefold()[:254]))

        self.retry_after = 0
        # Always lock IP then account. Rejected attempts do not extend a window.
        # Commit counters before the view runs, even if credentials are invalid.
        with transaction.atomic():
            now = timezone.now()
            limits = []
            for scope, identity in identities:
                maximum, seconds = settings.AUTH_LOGIN_THROTTLE_RATES[scope]
                if maximum < 1 or seconds < 1:
                    raise ImproperlyConfigured("Login throttle rates must be positive")
                key = salted_hmac(
                    f"accounts.login.{scope}", identity, algorithm="sha256",
                ).hexdigest()
                limit, _ = LoginRateLimit.objects.select_for_update().get_or_create(
                    key=key, defaults={"window_start": now},
                )
                expiry = limit.window_start + timedelta(seconds=seconds)
                if now >= expiry:
                    limit.window_start = now
                    limit.requests = 0
                    expiry = now + timedelta(seconds=seconds)
                if limit.requests >= maximum:
                    self.retry_after = max(self.retry_after, (expiry - now).total_seconds())
                limits.append(limit)
            if self.retry_after:
                return False
            for limit in limits:
                limit.requests += 1
                limit.save(update_fields=["window_start", "requests"])
        return True

    def wait(self):
        return self.retry_after


class GoogleLoginThrottle(LoginThrottle):
    # Google supplies/validates the identity. Never trust a client email or put
    # ID tokens in counters. Share the IP budget with password login.
    include_account = False

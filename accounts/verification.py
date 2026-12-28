"""Registration-only challenges. All state changes run in the caller's transaction."""

import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.utils import timezone
from django.utils.crypto import salted_hmac
from rest_framework.exceptions import Throttled

from .models import EmailVerificationLimit, UserProfile
from .throttling import client_ip


def locked_limit(scope, identity):
    key = salted_hmac(
        f"accounts.email_verification.{scope}", identity, algorithm="sha256",
    ).hexdigest()
    limit, _ = EmailVerificationLimit.objects.select_for_update().get_or_create(
        key=key, defaults={"window_start": timezone.now()},
    )
    return limit


def limit_verification(request, email, *, sending):
    # Always lock in this order. Resending never clears the verification budget.
    for scope, identity, max_sends, max_attempts in (
        ("ip", client_ip(request), 30, 100),
        ("email", email, 3, 5),
    ):
        limit = locked_limit(scope, identity)
        now = timezone.now()
        if now >= limit.window_start + timedelta(hours=1):
            limit.window_start = now
            limit.sends = limit.attempts = 0
        if limit.attempts >= max_attempts or (sending and limit.sends >= max_sends):
            raise Throttled(
                wait=(limit.window_start + timedelta(hours=1) - now).total_seconds(),
                detail="Too many verification requests. Please try again later.",
            )
        if sending:
            limit.sends += 1
        else:
            limit.attempts += 1
        limit.save()


def pending_profile(email):
    if email.casefold() == settings.PRIMARY_ADMIN_EMAIL.strip().casefold():
        return None
    # Only registrations issued a challenge here may activate. An inactive
    # or unverified legacy account alone is never authorization to reactivate.
    return UserProfile.objects.select_related("user").select_for_update().filter(
        user__email__iexact=email,
        user__is_active=False,
        user__is_staff=False,
        user__is_superuser=False,
        role__in=("farmer", "buyer"),
        is_email_verified=False,
        email_otp__isnull=False,
    ).first()


def _challenge(profile, code):
    return f"email-verification:{profile.user_id}:{profile.user.email.lower()}:{code}"


def issue_code(profile):
    code = f"{secrets.randbelow(1_000_000):06d}"
    profile.email_otp = make_password(_challenge(profile, code))
    profile.email_otp_expiry = timezone.now() + timedelta(minutes=10)
    profile.save(update_fields=["email_otp", "email_otp_expiry"])
    return code


def verify_code(profile, code):
    if (
        not profile
        or not profile.email_otp_expiry
        or timezone.now() >= profile.email_otp_expiry
        or not check_password(_challenge(profile, code), profile.email_otp)
    ):
        return False

    profile.email_otp = None
    profile.email_otp_expiry = None
    profile.is_email_verified = True
    profile.save(update_fields=["email_otp", "email_otp_expiry", "is_email_verified"])
    profile.user.is_active = True
    profile.user.save(update_fields=["is_active"])
    return True

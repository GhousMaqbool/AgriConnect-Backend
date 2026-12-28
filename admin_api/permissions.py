from django.conf import settings
from rest_framework.permissions import BasePermission


def is_primary_email(email):
    configured = settings.PRIMARY_ADMIN_EMAIL.strip().casefold()
    return bool(configured) and (email or "").strip().casefold() == configured


def can_access_admin(user):
    """Use the same live policy for protected APIs and the client navigation flag."""
    if not user or not user.is_authenticated or not user.is_active or not user.is_staff:
        return False
    if not is_primary_email(user.email):
        return False
    profile = getattr(user, "profile", None)
    return profile is not None and profile.role == "admin" and profile.is_email_verified


class IsStaffAdmin(BasePermission):
    message = "Primary administrator access is required."

    def has_permission(self, request, view):
        return can_access_admin(request.user)

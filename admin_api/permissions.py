from django.conf import settings
from rest_framework.permissions import BasePermission


class IsStaffAdmin(BasePermission):
    """
    Allow only the configured primary administrator.

    The account must be authenticated, active, Django staff, have the
    application admin role, and use PRIMARY_ADMIN_EMAIL.
    """

    message = "Primary administrator access is required."

    def has_permission(self, request, view):
        user = request.user

        if not user or not user.is_authenticated:
            return False

        if not user.is_active or not user.is_staff:
            return False

        primary_admin_email = (
            settings.PRIMARY_ADMIN_EMAIL
            .strip()
            .casefold()
        )
        if not primary_admin_email:
            return False

        user_email = (user.email or "").strip().casefold()
        if user_email != primary_admin_email:
            return False

        try:
            profile = user.profile
        except Exception:
            return False

        return profile.role == "admin"
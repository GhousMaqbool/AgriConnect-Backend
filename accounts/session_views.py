from django.contrib.auth.models import User
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.authentication import default_user_authentication_rule
from rest_framework_simplejwt.exceptions import InvalidToken
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.views import TokenRefreshView

from admin_api.permissions import can_access_admin

from .models import UserProfile
from .views import admin_login_error, email_login_error


def session_error(user):
    try:
        profile = user.profile
    except UserProfile.DoesNotExist:
        return Response(
            {"detail": "Account profile not available."},
            status=status.HTTP_403_FORBIDDEN,
        )
    error = admin_login_error(user, profile)
    if error is not None:
        return error
    return email_login_error(user, profile)


def session_user_allowed(user):
    # SimpleJWT checks this rule before issuing a new access token.
    return default_user_authentication_rule(user) and session_error(user) is None


class SessionRefreshSerializer(TokenRefreshSerializer):
    def validate(self, attrs):
        try:
            return super().validate(attrs)
        except User.DoesNotExist:
            raise InvalidToken("Account no longer exists.") from None


class SessionRefreshView(TokenRefreshView):
    serializer_class = SessionRefreshSerializer


class SessionView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        error = session_error(user)
        if error is not None:
            return error
        profile = user.profile

        return Response({
            "id": user.id,
            "username": user.username,
            "email": user.email,
            "role": profile.role,
            "can_access_admin": can_access_admin(user),
            "phone": profile.phone,
            "address": profile.address,
            "profile_image": (
                request.build_absolute_uri(profile.profile_image.url)
                if profile.profile_image else None
            ),
            "google_login": request.auth.get(
                "google_login", not user.has_usable_password()
            ),
        })

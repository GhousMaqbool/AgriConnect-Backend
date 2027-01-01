from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.debug import sensitive_post_parameters
from django.utils.decorators import method_decorator
from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from .session_views import session_error


class PasswordChangeSerializer(serializers.Serializer):
    current_password = serializers.CharField(write_only=True, trim_whitespace=False, max_length=128)
    new_password = serializers.CharField(write_only=True, trim_whitespace=False, max_length=128)


class PasswordChangeThrottle(UserRateThrottle):
    scope = "password_change"
    rate = "5/min"


@method_decorator(sensitive_post_parameters("current_password", "new_password"), name="dispatch")
class PasswordChangeView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [PasswordChangeThrottle]

    def post(self, request):
        serializer = PasswordChangeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        current = serializer.validated_data["current_password"]
        new = serializer.validated_data["new_password"]
        with transaction.atomic():
            user = get_object_or_404(User.objects.select_for_update(), pk=request.user.pk)
            error = session_error(user)
            if not user.is_active:
                return Response({"detail": "Account is inactive."}, status=403)
            if error is not None:
                return error
            if user.profile.role != "farmer":
                return Response({"detail": "Only farmer accounts can use this endpoint."}, status=403)
            if not user.has_usable_password():
                return Response({"current_password": ["This account has no password. Use password reset first."]}, status=400)
            if not user.check_password(current):
                return Response({"current_password": ["Current password is incorrect."]}, status=400)
            if current == new:
                return Response({"new_password": ["Choose a different password."]}, status=400)
            try:
                validate_password(new, user=user)
            except DjangoValidationError as error:
                return Response({"new_password": error.messages}, status=400)
            user.set_password(new)
            user.save(update_fields=["password"])
            # Invalidate any in-progress M-04 reset challenge as credentials changed.
            profile = user.profile
            profile.reset_otp = profile.reset_otp_expiry = None
            profile.reset_token_hash = profile.reset_token_expiry = None
            profile.reset_otp_attempts = 0
            profile.is_reset_otp_verified = False
            profile.save(update_fields=[
                "reset_otp", "reset_otp_expiry", "is_reset_otp_verified",
                "reset_token_hash", "reset_token_expiry", "reset_otp_attempts",
            ])
            tokens = OutstandingToken.objects.filter(user=user, expires_at__gt=timezone.now())
            BlacklistedToken.objects.bulk_create(
                [BlacklistedToken(token=token) for token in tokens], ignore_conflicts=True,
            )
        return Response({"message": "Password changed successfully. Please sign in again."})

import logging
import random
from datetime import timedelta

from google.auth.exceptions import GoogleAuthError
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token
from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.models import User
import requests
from django.utils import timezone

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from rest_framework_simplejwt.tokens import RefreshToken

from .serializers import (
    RegisterSerializer,
    LoginSerializer,
    GoogleLoginSerializer,
    ForgotPasswordSerializer,
    VerifyResetOTPSerializer,
    ResetPasswordSerializer,
    VerifyEmailOTPSerializer,
    UserProfileSerializer,
)
from .models import UserProfile


logger = logging.getLogger(__name__)


def send_otp_email(subject, message, recipient_email):
    """Send an OTP email through the Brevo HTTPS API."""

    if not settings.BREVO_API_KEY:
        raise ValueError("BREVO_API_KEY is not configured")

    url = "https://api.brevo.com/v3/smtp/email"

    headers = {
        "accept": "application/json",
        "content-type": "application/json",
        "api-key": settings.BREVO_API_KEY,
    }

    payload = {
        "sender": {
            "name": settings.DEFAULT_FROM_NAME,
            "email": settings.DEFAULT_FROM_EMAIL,
        },
        "to": [
            {
                "email": recipient_email,
            }
        ],
        "subject": subject,
        "textContent": message,
    }

    try:
        response = requests.post(
            url,
            json=payload,
            headers=headers,
            timeout=settings.EMAIL_TIMEOUT,
        )

        response.raise_for_status()

        if response.content:
            return response.json()

        return {"message": "Email sent successfully"}

    except requests.RequestException as error:
        response_body = ""

        if error.response is not None:
            response_body = error.response.text

        logger.exception(
            "Brevo API email sending failed for %s. Response: %s",
            recipient_email,
            response_body,
        )
        raise


class RegisterView(APIView):

    def post(self, request):
        serializer = RegisterSerializer(data=request.data)

        if not serializer.is_valid():
            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            user = serializer.save()
            profile = user.profile
        except Exception as error:
            logger.exception("Registration data could not be saved")
            return Response(
                {
                    "error": "Registration could not be completed.",
                    "details": str(error),
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        return Response(
            {
                "message": "User registered successfully.",
                "data": {
                    "id": user.id,
                    "username": user.username,
                    "email": user.email,
                    "role": profile.role,
                    "phone": profile.phone,
                    "address": profile.address,
                },
            },
            status=status.HTTP_201_CREATED,
        )


class VerifyEmailOTPView(APIView):

    def post(self, request):
        serializer = VerifyEmailOTPSerializer(data=request.data)

        if serializer.is_valid():
            email = serializer.validated_data["email"]
            otp = serializer.validated_data["otp"]

            try:
                user = User.objects.get(email=email)
            except User.DoesNotExist:
                return Response(
                    {"error": "Invalid email or OTP"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            profile = user.profile

            if profile.is_email_verified:
                return Response(
                    {"message": "Email already verified"},
                    status=status.HTTP_200_OK,
                )

            if profile.email_otp != otp:
                return Response(
                    {"error": "Invalid OTP"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if profile.email_otp_expiry is None or timezone.now() > profile.email_otp_expiry:
                return Response(
                    {"error": "OTP has expired"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            user.is_active = True
            user.save()

            profile.email_otp = None
            profile.email_otp_expiry = None
            profile.is_email_verified = True
            profile.save()

            return Response(
                {"message": "Email verified successfully. You can now login."},
                status=status.HTTP_200_OK,
            )

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class LoginView(APIView):

    def post(self, request):
        serializer = LoginSerializer(data=request.data)

        if not serializer.is_valid():
            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST,
            )

        email = serializer.validated_data["email"].strip().lower()
        password = serializer.validated_data["password"]

        try:
            user_obj = User.objects.select_related("profile").get(
                email__iexact=email,
            )
        except User.DoesNotExist:
            return Response(
                {"error": "Invalid email or password"},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        # Check the password before revealing account state. Django's
        # authenticate() returns None for inactive users, so check_password()
        # is required to distinguish a suspended account safely.
        if not user_obj.check_password(password):
            return Response(
                {"error": "Invalid email or password"},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        try:
            profile = user_obj.profile
        except Exception:
            logger.exception(
                "User profile was not found during login for %s",
                email,
            )
            return Response(
                {"error": "Your account profile could not be found."},
                status=status.HTTP_403_FORBIDDEN,
            )

        primary_admin_email = (
            settings.PRIMARY_ADMIN_EMAIL
            .strip()
            .casefold()
        )
        user_email = (
            user_obj.email or ""
        ).strip().casefold()

        has_admin_identity = (
            user_obj.is_staff
            or profile.role == "admin"
        )
        is_primary_admin_email = bool(
            primary_admin_email
        ) and user_email == primary_admin_email

        # Legacy or unauthorized administrator accounts must never receive
        # application access, even if their password is correct.
        if has_admin_identity and not is_primary_admin_email:
            return Response(
                {
                    "error": (
                        "This administrator account "
                        "is not authorized."
                    ),
                    "admin_access_denied": True,
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        # The configured primary email must also retain both Django staff
        # status and the application-level admin role.
        if is_primary_admin_email and (
            not user_obj.is_staff
            or profile.role != "admin"
        ):
            return Response(
                {
                    "error": (
                        "Primary administrator account "
                        "is not configured correctly."
                    ),
                    "admin_configuration_error": True,
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        if not profile.is_email_verified:
            return Response(
                {
                    "error": "Please verify your email before logging in.",
                    "requires_email_verification": True,
                    "email": user_obj.email,
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        if not user_obj.is_active:
            return Response(
                {
                    "error": (
                        "Your account has been suspended. "
                        "Please contact support."
                    ),
                    "account_suspended": True,
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        user = authenticate(
            request=request,
            username=user_obj.username,
            password=password,
        )

        if user is None:
            return Response(
                {"error": "Invalid email or password"},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        refresh = RefreshToken.for_user(user)
        full_name = user.get_full_name().strip() or user.username

        return Response(
            {
                "message": "Login successful",
                "user": {
                    "id": user.id,
                    "username": user.username,
                    "full_name": full_name,
                    "email": user.email,
                    "role": profile.role,
                    "phone": profile.phone,
                    "address": profile.address,
                },
                "tokens": {
                    "refresh": str(refresh),
                    "access": str(refresh.access_token),
                },
            },
            status=status.HTTP_200_OK,
        )


class GoogleLoginView(APIView):

    def post(self, request):
        serializer = GoogleLoginSerializer(data=request.data)

        if not serializer.is_valid():
            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            token_info = google_id_token.verify_oauth2_token(
                serializer.validated_data["id_token"],
                google_requests.Request(),
                settings.GOOGLE_CLIENT_ID,
            )
        except (GoogleAuthError, ValueError):
            return Response(
                {"error": "Invalid Google ID token"},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        email = (token_info.get("email") or "").strip().lower()
        if not email or token_info.get("email_verified") is not True:
            return Response(
                {"error": "Google account email is not verified"},
                status=status.HTTP_403_FORBIDDEN,
            )

        user = User.objects.select_related("profile").filter(
            email__iexact=email,
        ).first()

        if user is None:
            role = serializer.validated_data.get("role", "").strip().lower()
            if role not in {"farmer", "buyer"}:
                return Response(
                    {"needs_role": True},
                    status=status.HTTP_200_OK,
                )

            base_username = email.split("@")[0].replace(" ", "")
            username = base_username
            counter = 1

            while User.objects.filter(username=username).exists():
                username = f"{base_username}{counter}"
                counter += 1

            user = User.objects.create_user(
                username=username,
                email=email,
                password=None,
                first_name=(token_info.get("name") or "").strip(),
                is_active=True,
            )
            profile = UserProfile.objects.create(
                user=user,
                role=role,
                phone="",
                address="",
                is_email_verified=True,
            )
        else:
            try:
                profile = user.profile
            except UserProfile.DoesNotExist:
                logger.error(
                    "User profile was not found during Google login for %s",
                    email,
                )
                return Response(
                    {"error": "Your account profile could not be found."},
                    status=status.HTTP_403_FORBIDDEN,
                )

        if not user.is_active:
            return Response(
                {
                    "error": (
                        "Your account has been suspended. "
                        "Please contact support."
                    ),
                    "account_suspended": True,
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        refresh = RefreshToken.for_user(user)
        full_name = user.get_full_name().strip() or user.username

        return Response(
            {
                "message": "Login successful",
                "user": {
                    "id": user.id,
                    "username": user.username,
                    "full_name": full_name,
                    "email": user.email,
                    "role": profile.role,
                    "phone": profile.phone,
                    "address": profile.address,
                },
                "tokens": {
                    "refresh": str(refresh),
                    "access": str(refresh.access_token),
                },
            },
            status=status.HTTP_200_OK,
        )


class ForgotPasswordView(APIView):

    def post(self, request):
        serializer = ForgotPasswordSerializer(data=request.data)

        if not serializer.is_valid():
            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST,
            )

        email = serializer.validated_data["email"].strip().lower()

        try:
            user = User.objects.get(email__iexact=email)
        except User.DoesNotExist:
            return Response(
                {"error": "No account found with this email"},
                status=status.HTTP_404_NOT_FOUND,
            )

        try:
            profile = user.profile
        except Exception as error:
            logger.exception(
                "User profile not found for password reset: %s",
                email,
            )
            return Response(
                {
                    "error": "User profile could not be found.",
                    "details": str(error),
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        if profile.is_email_verified and not user.is_active:
            return Response(
                {
                    "error": (
                        "Your account has been suspended. "
                        "Please contact support."
                    ),
                    "account_suspended": True,
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        otp = str(random.randint(100000, 999999))

        profile.reset_otp = otp
        profile.reset_otp_expiry = (
            timezone.now() + timedelta(minutes=10)
        )
        profile.is_reset_otp_verified = False
        profile.save()

        try:
            send_otp_email(
                subject="AgriConnect Password Reset OTP",
                message=(
                    f"Your AgriConnect password reset OTP is {otp}. "
                    "This OTP will expire in 10 minutes."
                ),
                recipient_email=user.email,
            )
        except Exception as error:
            logger.exception(
                "Password reset OTP could not be sent to %s",
                user.email,
            )
            return Response(
                {
                    "error": "Password reset OTP could not be sent.",
                    "details": str(error),
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        return Response(
            {
                "message": "Password reset OTP sent to your email",
                "email": user.email,
            },
            status=status.HTTP_200_OK,
        )


class VerifyResetOTPView(APIView):

    def post(self, request):
        serializer = VerifyResetOTPSerializer(data=request.data)

        if serializer.is_valid():
            email = serializer.validated_data["email"]
            otp = serializer.validated_data["otp"]

            try:
                user = User.objects.get(email=email)
            except User.DoesNotExist:
                return Response(
                    {"error": "Invalid email or OTP"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            profile = user.profile

            if profile.reset_otp != otp:
                return Response(
                    {"error": "Invalid OTP"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if profile.reset_otp_expiry is None or timezone.now() > profile.reset_otp_expiry:
                return Response(
                    {"error": "OTP has expired"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            profile.is_reset_otp_verified = True
            profile.save()

            return Response(
                {"message": "OTP verified successfully"},
                status=status.HTTP_200_OK,
            )

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class ResetPasswordView(APIView):

    def post(self, request):
        serializer = ResetPasswordSerializer(data=request.data)

        if serializer.is_valid():
            email = serializer.validated_data["email"]
            otp = serializer.validated_data["otp"]
            new_password = serializer.validated_data["new_password"]

            try:
                user = User.objects.get(email=email)
            except User.DoesNotExist:
                return Response(
                    {"error": "Invalid email or OTP"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            profile = user.profile

            if profile.reset_otp != otp:
                return Response(
                    {"error": "Invalid OTP"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if profile.reset_otp_expiry is None or timezone.now() > profile.reset_otp_expiry:
                return Response(
                    {"error": "OTP has expired"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if not profile.is_reset_otp_verified:
                return Response(
                    {"error": "Please verify OTP first"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            user.set_password(new_password)
            # Never reactivate a suspended account through password reset.
            # Account activation is controlled by email verification or admin.
            user.save(update_fields=["password"])

            profile.reset_otp = None
            profile.reset_otp_expiry = None
            profile.is_reset_otp_verified = False
            profile.save()

            return Response(
                {"message": "Password reset successfully"},
                status=status.HTTP_200_OK,
            )

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class ProfileView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        serializer = UserProfileSerializer(request.user.profile)

        return Response(
            serializer.data,
            status=status.HTTP_200_OK,
        )

    def put(self, request):
        profile = request.user.profile

        serializer = UserProfileSerializer(
            profile,
            data=request.data,
            partial=True,
        )

        if serializer.is_valid():
            serializer.save()

            return Response(
                {
                    "message": "Profile updated successfully",
                    "data": serializer.data,
                },
                status=status.HTTP_200_OK,
            )

        return Response(
            serializer.errors,
            status=status.HTTP_400_BAD_REQUEST,
        )

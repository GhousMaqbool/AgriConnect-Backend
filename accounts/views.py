import logging
import secrets
from datetime import timedelta

from google.auth.exceptions import GoogleAuthError
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token
from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.utils.crypto import constant_time_compare, salted_hmac
import requests
from django.utils import timezone

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from rest_framework_simplejwt.tokens import RefreshToken

from admin_api.permissions import can_access_admin, is_primary_email

from .serializers import (
    RegisterSerializer,
    LoginSerializer,
    GoogleLoginSerializer,
    ForgotPasswordSerializer,
    VerifyResetOTPSerializer,
    ResetPasswordSerializer,
    VerifyEmailOTPSerializer,
    VerificationEmailSerializer,
    UserProfileSerializer,
)
from .models import PasswordResetRateLimit, UserProfile
from .throttling import LoginThrottle, GoogleLoginThrottle
from .verification import issue_code, limit_verification, locked_limit, pending_profile, verify_code


logger = logging.getLogger(__name__)


def admin_login_error(user, profile):
    is_primary = is_primary_email(user.email)

    if (user.is_staff or profile.role == "admin") and not is_primary:
        return Response(
            {
                "error": "This administrator account is not authorized.",
                "admin_access_denied": True,
            },
            status=status.HTTP_403_FORBIDDEN,
        )
    if is_primary and (not user.is_staff or profile.role != "admin"):
        return Response(
            {
                "error": "Primary administrator account is not configured correctly.",
                "admin_configuration_error": True,
            },
            status=status.HTTP_403_FORBIDDEN,
        )
    return None


def email_login_error(user, profile):
    if profile.is_email_verified:
        return None
    if (
        profile.email_otp and not user.is_active
        and profile.role in ("farmer", "buyer")
        and not user.is_staff and not user.is_superuser
    ):
        return Response(
            {
                "error": "Please verify your email before logging in.",
                "requires_email_verification": True,
                "email": user.email,
            },
            status=status.HTTP_403_FORBIDDEN,
        )
    if user.is_active:
        # Legacy accounts without a pending challenge cannot use resend.
        return Response(
            {"error": "Please contact support to verify your email."},
            status=status.HTTP_403_FORBIDDEN,
        )
    # Let the existing suspension check handle other inactive accounts.
    return None


def send_otp_email(subject, message, recipient_email, log_errors=True):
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

        if log_errors:
            logger.exception(
                "Brevo API email sending failed for %s. Response: %s",
                recipient_email,
                response_body,
            )
        raise


def deliver_verification_code(email, code):
    try:
        send_otp_email(
            subject="Verify your AgriConnect email",
            message=(
                f"Your AgriConnect email verification code is {code}. "
                "It expires in 10 minutes. If you didn't sign up, ignore this email."
            ),
            recipient_email=email,
            log_errors=False,
        )
    except Exception:
        # Provider errors can include the message body.
        logger.error("Registration email delivery failed.")
        return False
    return True


class RegisterView(APIView):
    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"]
        try:
            with transaction.atomic():
                limit_verification(request, email, sending=True)
                user = serializer.save()
                profile = user.profile
                code = issue_code(profile)
        except IntegrityError as error:
            if getattr(getattr(error.__cause__, "diag", None), "constraint_name", None) == "auth_user_email_ci_unique":
                return Response(
                    {"email": "This email is unavailable. Try logging in."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            return Response(
                {"error": "Registration could not be completed. Please try again."},
                status=status.HTTP_409_CONFLICT,
            )

        # Keep the inactive account recoverable via resend if Brevo is down.
        sent = deliver_verification_code(email, code)
        return Response(
            {
                "message": (
                    "Please verify your email before logging in." if sent
                    else "Email delivery failed. Please request another verification code."
                ),
                "requires_email_verification": True,
                "verification_email_sent": sent,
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


class ResendEmailOTPView(APIView):
    def post(self, request):
        serializer = VerificationEmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"]
        with transaction.atomic():
            limit_verification(request, email, sending=True)
            profile = pending_profile(email)
            if profile:
                code = issue_code(profile)
        if profile:
            deliver_verification_code(email, code)
        return Response({"message": "If verification is pending, a code will be sent."})


class VerifyEmailOTPView(APIView):
    def post(self, request):
        serializer = VerifyEmailOTPSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"]
        with transaction.atomic():
            limit_verification(request, email, sending=False)
            if not verify_code(pending_profile(email), serializer.validated_data["otp"]):
                return Response(
                    {"error": "Invalid or expired verification code."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        return Response({"message": "Email verified successfully. You can now login."})


class LoginView(APIView):
    throttle_classes = [LoginThrottle]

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

        admin_error = admin_login_error(user_obj, profile)
        if admin_error is not None:
            return admin_error

        verification_error = email_login_error(user_obj, profile)
        if verification_error is not None:
            return verification_error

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
                    "can_access_admin": can_access_admin(user),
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
    throttle_classes = [GoogleLoginThrottle]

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

            try:
                with transaction.atomic():
                    # Serialize first-time Google and password signups for this address.
                    locked_limit("email", email)
                    if email.casefold() == settings.PRIMARY_ADMIN_EMAIL.strip().casefold():
                        return Response(
                            {"error": "This email is reserved for administration."},
                            status=status.HTTP_403_FORBIDDEN,
                        )
                    if User.objects.filter(email__iexact=email).exists():
                        return Response(
                            {"error": "Account already exists. Please sign in again."},
                            status=status.HTTP_409_CONFLICT,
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
            except IntegrityError:
                return Response(
                    {"error": "Account registration conflicted. Please sign in again."},
                    status=status.HTTP_409_CONFLICT,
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

        admin_error = admin_login_error(user, profile)
        if admin_error is not None:
            return admin_error

        verification_error = email_login_error(user, profile)
        if verification_error is not None:
            return verification_error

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
        refresh["google_login"] = True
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
                    "can_access_admin": can_access_admin(user),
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


RESET_WINDOW = timedelta(hours=1)
RESET_GENERIC_MESSAGE = "If an eligible account exists, a reset code will be sent."
RESET_INVALID_MESSAGE = "Invalid or expired reset code."
RESET_THROTTLED_MESSAGE = "Too many reset attempts. Please try again later."


def reset_digest(purpose, value):
    return salted_hmac("accounts.password_reset." + purpose, value, algorithm="sha256").hexdigest()


def reset_rate_state(request, email, sending=False):
    # Called inside an atomic transaction; lock persistent counters shared by workers.
    now = timezone.now()
    identity = reset_digest("email", email)
    address = reset_digest("ip", request.META.get("REMOTE_ADDR", "unknown"))
    states = []
    for key in (identity, address):
        PasswordResetRateLimit.objects.get_or_create(key=key, defaults={"window_start": now})
        state = PasswordResetRateLimit.objects.select_for_update().get(key=key)
        if now >= state.window_start + RESET_WINDOW:
            state.window_start = now
            state.requests = state.sends = state.failures = 0
        states.append(state)
    email_state, ip_state = states
    blocked = (
        email_state.requests >= 20 or email_state.failures >= 5
        or (sending and email_state.sends >= 3)
        or ip_state.requests >= 100
    )
    if not blocked:
        email_state.requests += 1
        ip_state.requests += 1
        if sending:
            email_state.sends += 1
    for state in states:
        state.save()
    return email_state, blocked


def reset_profile(email):
    return UserProfile.objects.select_for_update().select_related("user").filter(
        user__email__iexact=email, user__is_active=True,
    ).first()


def reset_code_valid(profile, email, otp):
    return bool(
        profile and profile.reset_otp and profile.reset_otp_expiry
        and timezone.now() < profile.reset_otp_expiry
        and constant_time_compare(profile.reset_otp, reset_digest("otp", email + ":" + otp))
    )


def reset_throttled():
    return Response({"error": RESET_THROTTLED_MESSAGE}, status=status.HTTP_429_TOO_MANY_REQUESTS)


def deliver_password_reset_code(email, otp):
    """Reuse signup's transport; record only safe reset-delivery diagnostics."""
    try:
        result = send_otp_email(
            subject="AgriConnect Password Reset OTP",
            message=f"Your AgriConnect password reset OTP is {otp}. This OTP will expire in 10 minutes.",
            recipient_email=email,
            log_errors=False,
        )
    except Exception as error:
        # Do not log exception text, response bodies, recipients or credentials.
        http_status = None
        if isinstance(error, requests.Timeout):
            reason = "timeout"
        elif isinstance(error, requests.ConnectionError):
            reason = "connection"
        elif isinstance(error, requests.HTTPError):
            reason = "provider_rejected"
            candidate = getattr(error.response, "status_code", None)
            if isinstance(candidate, int) and 100 <= candidate <= 599:
                http_status = candidate
        elif not settings.BREVO_API_KEY:
            reason = "missing_configuration"
        else:
            reason = "unexpected_response"
        logger.error("Password reset email delivery failed: reason=%s status=%s.", reason, http_status)
        return False
    if not isinstance(result, dict) or not isinstance(result.get("messageId"), str) or not result["messageId"].strip():
        logger.error("Password reset email delivery failed: reason=missing_message_id.")
        return False
    # Provider acceptance is not proof of inbox delivery. Do not log messageId:
    # it can contain provider-controlled identifying information.
    logger.info("Password reset email accepted by provider.")
    return True


class ForgotPasswordView(APIView):
    def post(self, request):
        serializer = ForgotPasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"].strip().lower()
        delivery = None

        with transaction.atomic():
            _, blocked = reset_rate_state(request, email, sending=True)
            if blocked:
                return reset_throttled()
            profile = reset_profile(email)
            if profile:
                otp = f"{secrets.randbelow(1000000):06d}"
                profile.reset_otp = reset_digest("otp", email + ":" + otp)
                profile.reset_otp_expiry = timezone.now() + timedelta(minutes=10)
                profile.is_reset_otp_verified = False
                profile.save(update_fields=["reset_otp", "reset_otp_expiry", "is_reset_otp_verified"])
                delivery = (profile.user.email, otp)

        if delivery:
            deliver_password_reset_code(*delivery)
        else:
            logger.info("Password reset request skipped: no eligible active account.")
        # Keep the same acknowledgement for unknown, inactive and eligible
        # accounts, including delivery failures; never expose account existence.
        return Response({"message": RESET_GENERIC_MESSAGE}, status=status.HTTP_200_OK)


class VerifyResetOTPView(APIView):
    def post(self, request):
        serializer = VerifyResetOTPSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"].strip().lower()
        otp = serializer.validated_data["otp"]

        with transaction.atomic():
            rate, blocked = reset_rate_state(request, email)
            if blocked:
                return reset_throttled()
            profile = reset_profile(email)
            if not reset_code_valid(profile, email, otp):
                rate.failures += 1
                rate.save(update_fields=["failures"])
                return Response({"error": RESET_INVALID_MESSAGE}, status=status.HTTP_400_BAD_REQUEST)
            profile.is_reset_otp_verified = True
            profile.save(update_fields=["is_reset_otp_verified"])
        return Response({"message": "OTP verified successfully"}, status=status.HTTP_200_OK)


class ResetPasswordView(APIView):
    def post(self, request):
        serializer = ResetPasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"].strip().lower()
        otp = serializer.validated_data["otp"]

        with transaction.atomic():
            rate, blocked = reset_rate_state(request, email)
            if blocked:
                return reset_throttled()
            profile = reset_profile(email)
            if not reset_code_valid(profile, email, otp) or not profile.is_reset_otp_verified:
                rate.failures += 1
                rate.save(update_fields=["failures"])
                return Response({"error": RESET_INVALID_MESSAGE}, status=status.HTTP_400_BAD_REQUEST)
            user = profile.user
            user.set_password(serializer.validated_data["new_password"])
            user.save(update_fields=["password"])
            profile.reset_otp = None
            profile.reset_otp_expiry = None
            profile.is_reset_otp_verified = False
            profile.save(update_fields=["reset_otp", "reset_otp_expiry", "is_reset_otp_verified"])
        return Response({"message": "Password reset successfully"}, status=status.HTTP_200_OK)


class ProfileView(APIView):
    permission_classes = [IsAuthenticated]

    def get_profile(self, user):
        from inquiries.ratings import with_farmer_ratings
        return with_farmer_ratings(
            UserProfile.objects.select_related('user'), 'user_id',
        ).get(user=user)

    def get(self, request):
        serializer = UserProfileSerializer(self.get_profile(request.user))

        return Response(
            serializer.data,
            status=status.HTTP_200_OK,
        )

    def put(self, request):
        profile = self.get_profile(request.user)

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

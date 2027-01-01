import logging
import secrets
from datetime import timedelta
from math import ceil

from google.auth.exceptions import GoogleAuthError
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token
from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.utils.crypto import constant_time_compare, salted_hmac
import requests
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables

from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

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
from .throttling import LoginThrottle, GoogleLoginThrottle, client_ip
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
RESET_LIFETIME = timedelta(minutes=10)
RESET_GENERIC_MESSAGE = "If an eligible account exists, a reset code will be sent."
RESET_INVALID_MESSAGE = "Invalid or expired reset code."
RESET_TOKEN_INVALID_MESSAGE = "Invalid or expired reset token."
RESET_FIELDS = [
    "reset_otp", "reset_otp_expiry", "is_reset_otp_verified",
    "reset_otp_attempts", "reset_token_hash", "reset_token_expiry",
]


def reset_digest(purpose, value):
    return salted_hmac("accounts.password_reset." + purpose, value, algorithm="sha256").hexdigest()


def reset_rate_state(request, email, sending=False):
    # The caller owns the transaction. Consistent IP -> email lock ordering
    # serializes requests across workers, even when a counter is first created.
    now = timezone.now()
    states = []
    for scope, identity in (("ip", client_ip(request)), ("email", email)):
        state, _ = PasswordResetRateLimit.objects.select_for_update().get_or_create(
            key=reset_digest(scope, identity), defaults={"window_start": now},
        )
        if now >= state.window_start + RESET_WINDOW:
            state.window_start = now
            state.requests = state.failures = 0
        state.send_times = [stamp for stamp in state.send_times if stamp > (now - RESET_WINDOW).timestamp()]
        state.sends = len(state.send_times)
        states.append(state)
    ip_state, email_state = states
    wait = 0
    message = "Too many reset attempts. Please try again later."
    if sending:
        for state in states:
            if len(state.send_times) >= 5:
                wait = max(wait, state.send_times[0] + RESET_WINDOW.total_seconds() - now.timestamp())
        if wait:
            message = "Too many reset code requests. Please try again later."
        elif email_state.send_times:
            wait = max(0, email_state.send_times[-1] + 60 - now.timestamp())
            message = "Please wait 60 seconds between reset code requests."
    else:
        # Retain the existing additional abuse limits for verify/reset calls.
        for state, maximum in ((ip_state, 100), (email_state, 20)):
            if state.requests >= maximum:
                wait = max(wait, (state.window_start + RESET_WINDOW - now).total_seconds())
    if not wait:
        for state in states:
            if sending:
                state.send_times.append(now.timestamp())
                state.sends += 1
            else:
                state.requests += 1
    for state in states:
        state.save()
    return email_state, ceil(wait), message


def reset_profile(email):
    # Match the password-change lock order: user first, then profile. This also
    # coordinates with account suspension, which updates the user row.
    user = User.objects.select_for_update().filter(email__iexact=email, is_active=True).first()
    if user is None:
        return None
    profile = UserProfile.objects.select_for_update().filter(user=user).first()
    if profile:
        profile.user = user
    return profile


@sensitive_variables()
def reset_code_valid(profile, email, otp):
    matches = constant_time_compare(
        profile.reset_otp if profile and profile.reset_otp else "0" * 64,
        reset_digest("otp", email + ":" + otp),
    )
    return bool(
        matches and profile and profile.reset_otp_expiry
        and timezone.now() < profile.reset_otp_expiry
        and profile.reset_otp_attempts < 5
    )


@sensitive_variables()
def reset_token_digest(profile, email, token):
    # Bind authorization to the current password as well as the email. A
    # password change through any path invalidates a previously issued token.
    password = profile.user.password if profile else ""
    return reset_digest("token", email + ":" + password + ":" + token)


@sensitive_variables()
def reset_token_valid(profile, email, token):
    matches = constant_time_compare(
        profile.reset_token_hash if profile and profile.reset_token_hash else "0" * 64,
        reset_token_digest(profile, email, token),
    )
    return bool(
        matches and profile and profile.reset_token_expiry
        and timezone.now() < profile.reset_token_expiry
    )


def reset_throttled(wait, message):
    return Response({"error": message}, status=status.HTTP_429_TOO_MANY_REQUESTS,
                    headers={"Retry-After": str(wait)})


@sensitive_variables()
def deliver_password_reset_code(email, otp):
    try:
        sent = send_mail(
            subject="AgriConnect Password Reset OTP",
            message=(
                f"Your AgriConnect password reset OTP is {otp}. "
                "It expires in 10 minutes. "
                "Ignore this email if you did not request a password reset."
            ),
            from_email=settings.DEFAULT_FROM_EMAIL or None,
            recipient_list=[email],
            fail_silently=False,
        )
    except Exception:
        # SMTP exceptions can contain credentials or message bodies. Never log
        # exception text/tracebacks, recipients, OTPs or provider responses.
        logger.error("Password reset email delivery failed.")
        return False
    if sent != 1:
        logger.error("Password reset email was not accepted by the email backend.")
        return False
    return True


@method_decorator(sensitive_post_parameters("otp", "reset_token", "new_password"), name="dispatch")
class ForgotPasswordView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    @sensitive_variables()
    def post(self, request):
        serializer = ForgotPasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"].strip().lower()
        with transaction.atomic():
            _, wait, message = reset_rate_state(request, email, sending=True)
            if wait:
                return reset_throttled(wait, message)
            profile = reset_profile(email)
            if profile:
                otp = f"{secrets.randbelow(1000000):06d}"
                profile.reset_otp = reset_digest("otp", email + ":" + otp)
                profile.reset_otp_expiry = timezone.now() + RESET_LIFETIME
                profile.reset_otp_attempts = 0
                profile.is_reset_otp_verified = False
                profile.reset_token_hash = profile.reset_token_expiry = None
                profile.save(update_fields=RESET_FIELDS)
                transaction.on_commit(lambda: deliver_password_reset_code(profile.user.email, otp))
        # Identical acknowledgement for unknown/inactive accounts and delivery
        # failures. Rate counters are updated for every syntactically valid email.
        return Response({"message": RESET_GENERIC_MESSAGE}, status=status.HTTP_200_OK)


@method_decorator(sensitive_post_parameters("otp", "reset_token", "new_password"), name="dispatch")
class VerifyResetOTPView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    @sensitive_variables()
    def post(self, request):
        serializer = VerifyResetOTPSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"].strip().lower()
        otp = serializer.validated_data["otp"]
        with transaction.atomic():
            rate, wait, message = reset_rate_state(request, email)
            if wait:
                return reset_throttled(wait, message)
            profile = reset_profile(email)
            if not reset_code_valid(profile, email, otp):
                rate.failures += 1
                rate.save(update_fields=["failures"])
                if profile and profile.reset_otp:
                    profile.reset_otp_attempts += 1
                    if profile.reset_otp_attempts >= 5 or not profile.reset_otp_expiry or timezone.now() >= profile.reset_otp_expiry:
                        profile.reset_otp = profile.reset_otp_expiry = None
                    profile.save(update_fields=["reset_otp_attempts", "reset_otp", "reset_otp_expiry"])
                return Response({"error": RESET_INVALID_MESSAGE}, status=status.HTTP_400_BAD_REQUEST)
            reset_token = secrets.token_urlsafe(32)
            profile.reset_token_hash = reset_token_digest(profile, email, reset_token)
            profile.reset_token_expiry = timezone.now() + RESET_LIFETIME
            profile.reset_otp = profile.reset_otp_expiry = None
            profile.is_reset_otp_verified = False
            profile.save(update_fields=RESET_FIELDS)
        return Response({"message": "OTP verified successfully", "reset_token": reset_token}, status=status.HTTP_200_OK)


@method_decorator(sensitive_post_parameters("otp", "reset_token", "new_password"), name="dispatch")
class ResetPasswordView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    @sensitive_variables()
    def post(self, request):
        serializer = ResetPasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"].strip().lower()
        token = serializer.validated_data["reset_token"]
        with transaction.atomic():
            _, wait, message = reset_rate_state(request, email)
            if wait:
                return reset_throttled(wait, message)
            profile = reset_profile(email)
            if not reset_token_valid(profile, email, token):
                return Response({"error": RESET_TOKEN_INVALID_MESSAGE}, status=status.HTTP_400_BAD_REQUEST)
            user = profile.user
            new_password = serializer.validated_data["new_password"]
            try:
                validate_password(new_password, user=user)
            except DjangoValidationError as error:
                return Response({"new_password": error.messages}, status=status.HTTP_400_BAD_REQUEST)
            user.set_password(new_password)
            user.save(update_fields=["password"])
            profile.reset_otp = profile.reset_otp_expiry = None
            profile.reset_token_hash = profile.reset_token_expiry = None
            profile.reset_otp_attempts = 0
            profile.is_reset_otp_verified = False
            profile.save(update_fields=RESET_FIELDS)
            BlacklistedToken.objects.bulk_create([
                BlacklistedToken(token=token)
                for token in OutstandingToken.objects.filter(user=user)
            ], ignore_conflicts=True)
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

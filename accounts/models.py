from django.contrib.auth.models import User
from django.db import models


class UserProfile(models.Model):
    ROLE_CHOICES = (
        ("farmer", "Farmer"),
        ("buyer", "Buyer"),
        ("admin", "Admin"),
    )

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="profile",
    )

    role = models.CharField(
        max_length=10,
        choices=ROLE_CHOICES,
    )

    phone = models.CharField(
        max_length=15,
        blank=True,
        null=True,
    )

    address = models.TextField(
        blank=True,
        null=True,
    )

    profile_image = models.ImageField(
        upload_to="profile_images/",
        blank=True,
        null=True,
    )

    # Forgot password OTP
    reset_otp = models.CharField(
        max_length=64,
        blank=True,
        null=True,
    )

    reset_otp_expiry = models.DateTimeField(
        blank=True,
        null=True,
    )

    is_reset_otp_verified = models.BooleanField(
        default=False,
    )

    reset_otp_attempts = models.PositiveSmallIntegerField(default=0)
    reset_token_hash = models.CharField(max_length=64, blank=True, null=True, editable=False)
    reset_token_expiry = models.DateTimeField(blank=True, null=True, editable=False)

    # Email verification OTP
    email_otp = models.CharField(
        max_length=128,
        editable=False,
        blank=True,
        null=True,
    )

    email_otp_expiry = models.DateTimeField(
        blank=True,
        null=True,
    )

    is_email_verified = models.BooleanField(
        default=False,
    )

    def __str__(self):
        display_name = (
            self.user.first_name.strip()
            if self.user.first_name
            else self.user.username
        )

        return f"{display_name} - {self.role}"


class PasswordResetRateLimit(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    window_start = models.DateTimeField()
    requests = models.PositiveIntegerField(default=0)
    sends = models.PositiveIntegerField(default=0)
    failures = models.PositiveIntegerField(default=0)
    # At most five accepted request timestamps, for a rolling one-hour window.
    send_times = models.JSONField(default=list)


class EmailVerificationLimit(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    window_start = models.DateTimeField()
    sends = models.PositiveIntegerField(default=0)
    attempts = models.PositiveIntegerField(default=0)


class LoginRateLimit(models.Model):
    # Keyed hashes only: never store credentials or raw email/IP in counters.
    key = models.CharField(max_length=64, primary_key=True)
    window_start = models.DateTimeField(db_index=True)
    requests = models.PositiveIntegerField(default=0)

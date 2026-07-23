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
        max_length=6,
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

    # Email verification OTP
    email_otp = models.CharField(
        max_length=6,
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
from django.conf import settings
from django.contrib.auth.models import User
from rest_framework import serializers

from .models import UserProfile


PUBLIC_ROLE_CHOICES = (
    ("farmer", "Farmer"),
    ("buyer", "Buyer"),
)


class RegisterSerializer(serializers.Serializer):
    username = serializers.CharField()
    email = serializers.EmailField()
    password = serializers.CharField(
        write_only=True,
        min_length=6,
    )
    password2 = serializers.CharField(
        write_only=True,
        min_length=6,
    )
    role = serializers.ChoiceField(
        choices=PUBLIC_ROLE_CHOICES,
    )
    phone = serializers.CharField(
        required=False,
        allow_blank=True,
    )
    address = serializers.CharField(
        required=False,
        allow_blank=True,
    )

    def validate(self, data):
        if data["password"] != data["password2"]:
            raise serializers.ValidationError(
                {"password": "Passwords do not match"}
            )

        clean_email = data["email"].strip().lower()
        data["email"] = clean_email

        existing_user = User.objects.filter(
            email__iexact=clean_email,
        ).first()

        if existing_user:
            try:
                profile = existing_user.profile
            except UserProfile.DoesNotExist:
                profile = None

            primary_admin_email = (
                settings.PRIMARY_ADMIN_EMAIL
                .strip()
                .casefold()
            )

            is_protected_admin = (
                existing_user.is_staff
                or (
                    profile is not None
                    and profile.role == "admin"
                )
                or (
                    bool(primary_admin_email)
                    and clean_email.casefold()
                    == primary_admin_email
                )
            )

            if is_protected_admin:
                raise serializers.ValidationError(
                    {"email": "Email already exists"}
                )

            if (
                existing_user.is_active
                and profile is not None
                and profile.is_email_verified
            ):
                raise serializers.ValidationError(
                    {"email": "Email already exists"}
                )

            data["existing_incomplete_user"] = existing_user

        return data

    def create(self, validated_data):
        existing_user = validated_data.pop(
            "existing_incomplete_user",
            None,
        )
        validated_data.pop("password2", None)

        full_name = validated_data["username"].strip()
        email = validated_data["email"].strip().lower()
        password = validated_data["password"]
        role = validated_data["role"]
        phone = validated_data.get("phone", "").strip()
        address = validated_data.get("address", "").strip()

        if existing_user:
            existing_user.first_name = full_name
            existing_user.email = email
            existing_user.set_password(password)
            existing_user.is_active = True
            existing_user.save(
                update_fields=[
                    "first_name",
                    "email",
                    "password",
                    "is_active",
                ],
            )

            profile, _ = UserProfile.objects.get_or_create(
                user=existing_user,
                defaults={
                    "role": role,
                    "phone": phone,
                    "address": address,
                    "is_email_verified": True,
                },
            )
            profile.role = role
            profile.phone = phone
            profile.address = address
            profile.email_otp = None
            profile.email_otp_expiry = None
            profile.is_email_verified = True
            profile.save()
            return existing_user

        base_username = email.split("@")[0].replace(" ", "")
        username = base_username
        counter = 1

        while User.objects.filter(username=username).exists():
            username = f"{base_username}{counter}"
            counter += 1

        user = User.objects.create_user(
            username=username,
            email=email,
            password=password,
            first_name=full_name,
            is_active=True,
        )
        UserProfile.objects.create(
            user=user,
            role=role,
            phone=phone,
            address=address,
            email_otp=None,
            email_otp_expiry=None,
            is_email_verified=True,
        )
        return user


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)


class GoogleLoginSerializer(serializers.Serializer):
    id_token = serializers.CharField(write_only=True)
    role = serializers.CharField(
        required=False,
        allow_blank=True,
    )


class ForgotPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField()


class VerifyResetOTPSerializer(serializers.Serializer):
    email = serializers.EmailField()
    otp = serializers.CharField(max_length=6)


class ResetPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField()
    otp = serializers.CharField(max_length=6)
    new_password = serializers.CharField(
        min_length=6,
        write_only=True,
    )


class VerifyEmailOTPSerializer(serializers.Serializer):
    email = serializers.EmailField()
    otp = serializers.CharField(max_length=6)


class UserProfileSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(
        source="user.first_name",
        required=False,
        allow_blank=True,
    )
    email = serializers.EmailField(
        source="user.email",
        read_only=True,
    )
    date_joined = serializers.DateTimeField(
        source="user.date_joined",
        read_only=True,
    )
    is_verified = serializers.BooleanField(
        source="is_email_verified",
        read_only=True,
    )
    profile_image = serializers.ImageField(
        required=False,
        allow_null=True,
    )

    class Meta:
        model = UserProfile
        fields = [
            "id",
            "full_name",
            "email",
            "role",
            "phone",
            "address",
            "profile_image",
            "is_verified",
            "date_joined",
        ]
        read_only_fields = [
            "id",
            "email",
            "role",
            "is_verified",
            "date_joined",
        ]

    def validate_full_name(self, value):
        clean_name = value.strip()
        if not clean_name:
            raise serializers.ValidationError(
                "Full name cannot be empty."
            )
        return clean_name

    def validate_phone(self, value):
        return value.strip()

    def validate_address(self, value):
        return value.strip()

    def update(self, instance, validated_data):
        user_data = validated_data.pop("user", {})
        first_name = user_data.get("first_name")

        if first_name is not None:
            instance.user.first_name = first_name.strip()
            instance.user.save(update_fields=["first_name"])

        if "phone" in validated_data:
            instance.phone = validated_data["phone"]
        if "address" in validated_data:
            instance.address = validated_data["address"]
        if "profile_image" in validated_data:
            instance.profile_image = validated_data["profile_image"]

        instance.save()
        return instance

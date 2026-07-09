import random
from datetime import timedelta

from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework import serializers

from .models import UserProfile


class RegisterSerializer(serializers.Serializer):
    username = serializers.CharField()
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, min_length=6)
    password2 = serializers.CharField(write_only=True, min_length=6)
    role = serializers.ChoiceField(choices=UserProfile.ROLE_CHOICES)
    phone = serializers.CharField(required=False, allow_blank=True)
    address = serializers.CharField(required=False, allow_blank=True)

    def validate(self, data):
        if data["password"] != data["password2"]:
            raise serializers.ValidationError(
                {"password": "Passwords do not match"}
            )

        existing_user = User.objects.filter(email=data["email"]).first()

        if existing_user:
            profile = existing_user.profile

            if profile.is_email_verified:
                raise serializers.ValidationError(
                    {"email": "Email already exists"}
                )

            data["existing_unverified_user"] = existing_user

        return data

    def create(self, validated_data):
        existing_user = validated_data.pop("existing_unverified_user", None)

        full_name = validated_data["username"]
        email = validated_data["email"]
        password = validated_data["password"]
        role = validated_data["role"]
        phone = validated_data.get("phone", "")
        address = validated_data.get("address", "")

        otp = str(random.randint(100000, 999999))

        if existing_user:
            existing_user.first_name = full_name
            existing_user.set_password(password)
            existing_user.is_active = False
            existing_user.save()

            profile = existing_user.profile
            profile.role = role
            profile.phone = phone
            profile.address = address
            profile.email_otp = otp
            profile.email_otp_expiry = timezone.now() + timedelta(minutes=10)
            profile.is_email_verified = False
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
            is_active=False,
        )

        UserProfile.objects.create(
            user=user,
            role=role,
            phone=phone,
            address=address,
            email_otp=otp,
            email_otp_expiry=timezone.now() + timedelta(minutes=10),
            is_email_verified=False,
        )

        return user


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)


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
        write_only=True
    )


class VerifyEmailOTPSerializer(serializers.Serializer):
    email = serializers.EmailField()
    otp = serializers.CharField(max_length=6)


class UserProfileSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    username = serializers.CharField(
        source="user.first_name",
        required=False,
        allow_blank=True
    )
    email = serializers.EmailField(
        source="user.email",
        read_only=True
    )
    role = serializers.CharField(read_only=True)
    phone = serializers.CharField(
        required=False,
        allow_blank=True
    )
    address = serializers.CharField(
        required=False,
        allow_blank=True
    )

    def update(self, instance, validated_data):
        user_data = validated_data.pop("user", {})

        if "first_name" in user_data:
            instance.user.first_name = user_data["first_name"]
            instance.user.save()

        instance.phone = validated_data.get("phone", instance.phone)
        instance.address = validated_data.get("address", instance.address)
        instance.save()

        return instance
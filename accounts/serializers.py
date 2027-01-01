from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from rest_framework import serializers

from .models import UserProfile


PUBLIC_ROLE_CHOICES = (
    ("farmer", "Farmer"),
    ("buyer", "Buyer"),
)


class RegisterSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    email = serializers.EmailField(max_length=254)
    password = serializers.CharField(
        write_only=True,
        trim_whitespace=False,
        min_length=6,
    )
    password2 = serializers.CharField(
        write_only=True,
        trim_whitespace=False,
        min_length=6,
    )
    role = serializers.ChoiceField(
        choices=PUBLIC_ROLE_CHOICES,
    )
    phone = serializers.CharField(
        max_length=15,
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
        candidate = User(
            username=clean_email.split("@")[0], email=clean_email,
            first_name=data["username"],
        )
        try:
            validate_password(data["password"], candidate)
        except ValidationError as error:
            raise serializers.ValidationError({"password": error.messages})
        return data

    def create(self, validated_data):
        email = validated_data["email"]
        # The view holds the email lock through this check and both inserts.
        if (
            email.casefold() == settings.PRIMARY_ADMIN_EMAIL.strip().casefold()
            or User.objects.filter(email__iexact=email).exists()
        ):
            raise serializers.ValidationError({"email": "This email is unavailable. Try logging in."})
        base_username = email.split("@")[0].replace(" ", "")
        username = base_username
        counter = 1
        while User.objects.filter(username=username).exists():
            username = f"{base_username}{counter}"
            counter += 1

        user = User.objects.create_user(
            username=username,
            email=email,
            password=validated_data["password"],
            first_name=validated_data["username"],
            is_active=False,
        )
        UserProfile.objects.create(
            user=user,
            role=validated_data["role"],
            phone=validated_data.get("phone", ""),
            address=validated_data.get("address", ""),
            is_email_verified=False,
        )
        return user


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class GoogleLoginSerializer(serializers.Serializer):
    id_token = serializers.CharField(write_only=True)
    role = serializers.CharField(
        required=False,
        allow_blank=True,
    )


class ForgotPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)


class VerifyResetOTPSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    otp = serializers.RegexField(r"^[0-9]{6}\Z", write_only=True, trim_whitespace=False)


class ResetPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    reset_token = serializers.CharField(write_only=True, max_length=128, trim_whitespace=False)
    new_password = serializers.CharField(
        write_only=True,
        max_length=128,
        trim_whitespace=False,
    )


class VerificationEmailSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)

    def validate_email(self, value):
        return value.strip().lower()


class VerifyEmailOTPSerializer(VerificationEmailSerializer):
    otp = serializers.RegexField(r"^[0-9]{6}\Z", write_only=True)


class UserProfileSerializer(serializers.ModelSerializer):
    avg_rating = serializers.FloatField(read_only=True, default=None)
    rating_count = serializers.IntegerField(read_only=True, default=0)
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
            "avg_rating",
            "rating_count",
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

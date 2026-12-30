from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction
from rest_framework import serializers

from crops.models import Crop
from crops.serializers import CropImagesField


class AdminProfileSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    username = serializers.CharField(read_only=True)
    email = serializers.EmailField(read_only=True)
    first_name = serializers.CharField(required=False, allow_blank=True, max_length=150)
    last_name = serializers.CharField(required=False, allow_blank=True, max_length=150)
    phone = serializers.CharField(
        source="profile.phone",
        required=False,
        allow_blank=True,
        allow_null=True,
        max_length=15,
    )
    address = serializers.CharField(
        source="profile.address",
        required=False,
        allow_blank=True,
        allow_null=True,
    )
    role = serializers.CharField(source="profile.role", read_only=True)
    is_email_verified = serializers.BooleanField(
        source="profile.is_email_verified",
        read_only=True,
    )
    is_active = serializers.BooleanField(read_only=True)
    date_joined = serializers.DateTimeField(read_only=True)
    last_login = serializers.DateTimeField(read_only=True, allow_null=True)

    def validate_phone(self, value):
        if value in (None, ""):
            return value

        allowed_characters = set("0123456789+()- ")
        if any(character not in allowed_characters for character in value):
            raise serializers.ValidationError(
                "Enter a valid phone number using digits and optional +, spaces, parentheses, or hyphens."
            )

        if value.count("+") > 1 or ("+" in value and not value.startswith("+")):
            raise serializers.ValidationError("Enter a valid phone number.")

        digit_count = sum(character.isdigit() for character in value)
        if digit_count < 7:
            raise serializers.ValidationError(
                "Phone number must contain at least 7 digits."
            )

        return value

    def validate(self, attrs):
        allowed_fields = {"first_name", "last_name", "phone", "address"}
        unexpected = set(self.initial_data) - allowed_fields
        if unexpected:
            raise serializers.ValidationError(
                {field: "This field cannot be updated." for field in sorted(unexpected)}
            )
        return attrs

    def update(self, instance, validated_data):
        profile_data = validated_data.pop("profile", {})

        with transaction.atomic():
            for field in ("first_name", "last_name"):
                if field in validated_data:
                    setattr(instance, field, validated_data[field])

            user_update_fields = [
                field for field in ("first_name", "last_name")
                if field in validated_data
            ]
            if user_update_fields:
                instance.save(update_fields=user_update_fields)

            profile = instance.profile
            profile_update_fields = []
            for field in ("phone", "address"):
                if field in profile_data:
                    setattr(profile, field, profile_data[field])
                    profile_update_fields.append(field)
            if profile_update_fields:
                profile.save(update_fields=profile_update_fields)

        return instance


class AdminUserSummarySerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    username = serializers.CharField(read_only=True)
    email = serializers.EmailField(read_only=True)
    first_name = serializers.CharField(read_only=True)
    last_name = serializers.CharField(read_only=True)
    role = serializers.SerializerMethodField()

    def get_role(self, obj):
        profile = getattr(obj, "profile", None)
        return profile.role if profile else None


class AdminUserSerializer(AdminUserSummarySerializer):
    phone = serializers.SerializerMethodField()
    address = serializers.SerializerMethodField()
    is_active = serializers.BooleanField(read_only=True)
    is_staff = serializers.BooleanField(read_only=True)
    is_superuser = serializers.BooleanField(read_only=True)
    is_email_verified = serializers.SerializerMethodField()
    date_joined = serializers.DateTimeField(read_only=True)
    last_login = serializers.DateTimeField(read_only=True, allow_null=True)
    crop_count = serializers.IntegerField(read_only=True, default=0)
    buyer_inquiry_count = serializers.IntegerField(read_only=True, default=0)
    farmer_inquiry_count = serializers.IntegerField(read_only=True, default=0)
    notification_count = serializers.IntegerField(read_only=True, default=0)

    def get_phone(self, obj):
        profile = getattr(obj, "profile", None)
        return profile.phone if profile else None

    def get_address(self, obj):
        profile = getattr(obj, "profile", None)
        return profile.address if profile else None

    def get_is_email_verified(self, obj):
        profile = getattr(obj, "profile", None)
        return profile.is_email_verified if profile else False


class RecentUserSerializer(AdminUserSummarySerializer):
    is_active = serializers.BooleanField(read_only=True)
    is_email_verified = serializers.SerializerMethodField()
    date_joined = serializers.DateTimeField(read_only=True)

    def get_is_email_verified(self, obj):
        profile = getattr(obj, "profile", None)
        return profile.is_email_verified if profile else False


class AdminCropSummarySerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)
    category = serializers.CharField(read_only=True)
    status = serializers.CharField(read_only=True)


class AdminCropSerializer(serializers.ModelSerializer):
    images = CropImagesField(source='*', read_only=True)
    farmer = AdminUserSummarySerializer(read_only=True)
    inquiry_count = serializers.IntegerField(read_only=True, default=0)
    pending_inquiry_count = serializers.IntegerField(read_only=True, default=0)
    accepted_inquiry_count = serializers.IntegerField(read_only=True, default=0)
    rejected_inquiry_count = serializers.IntegerField(read_only=True, default=0)
    completed_inquiry_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Crop
        fields = [
            "id", "farmer", "name", "category", "description", "quantity",
            "unit", "price_per_unit", "farm_location", "estimated_harvest_date",
            "image", "images", "status", "is_organic", "is_delivery_available",
            "is_premium_grade", "created_at", "updated_at", "inquiry_count",
            "pending_inquiry_count", "accepted_inquiry_count",
            "rejected_inquiry_count", "completed_inquiry_count",
        ]


class RecentCropSerializer(serializers.ModelSerializer):
    farmer = AdminUserSummarySerializer(read_only=True)

    class Meta:
        model = Crop
        fields = [
            "id", "name", "category", "status", "price_per_unit", "quantity",
            "unit", "farmer", "created_at",
        ]


class AdminInquirySerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    message = serializers.CharField(read_only=True)
    offered_price = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True, allow_null=True)
    quantity_requested = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True, allow_null=True)
    status = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)
    crop = AdminCropSummarySerializer(read_only=True)
    buyer = AdminUserSummarySerializer(read_only=True)
    farmer = AdminUserSummarySerializer(read_only=True)
    has_conversation = serializers.SerializerMethodField()
    conversation_id = serializers.SerializerMethodField()
    message_count = serializers.IntegerField(read_only=True, default=0)

    def _conversation(self, obj):
        try:
            return obj.conversation
        except (AttributeError, ObjectDoesNotExist):
            return None

    def get_has_conversation(self, obj):
        return self._conversation(obj) is not None

    def get_conversation_id(self, obj):
        conversation = self._conversation(obj)
        return conversation.id if conversation else None


class RecentInquirySerializer(AdminInquirySerializer):
    def get_fields(self):
        fields = super().get_fields()
        allowed = {
            "id", "status", "offered_price", "quantity_requested", "crop",
            "buyer", "farmer", "created_at",
        }
        return {name: field for name, field in fields.items() if name in allowed}


class UserStatusUpdateSerializer(serializers.Serializer):
    is_active = serializers.BooleanField()

    def validate(self, attrs):
        unexpected = set(self.initial_data) - {"is_active"}
        if unexpected:
            raise serializers.ValidationError(
                {field: "This field is not allowed." for field in sorted(unexpected)}
            )
        return attrs


class CropStatusUpdateSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=Crop.STATUS_CHOICES)

    def validate(self, attrs):
        unexpected = set(self.initial_data) - {"status"}
        if unexpected:
            raise serializers.ValidationError(
                {field: "This field is not allowed." for field in sorted(unexpected)}
            )
        return attrs

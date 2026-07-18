from rest_framework import serializers

from .models import Crop


class CropSerializer(serializers.ModelSerializer):
    farmer_name = serializers.SerializerMethodField()
    image_url = serializers.SerializerMethodField()

    class Meta:
        model = Crop

        fields = [
            "id",
            "farmer",
            "farmer_name",

            "name",
            "category",
            "description",

            "quantity",
            "unit",
            "price_per_unit",

            "farm_location",
            "estimated_harvest_date",

            "image",
            "image_url",

            "status",

            "is_organic",
            "is_delivery_available",
            "is_premium_grade",

            "created_at",
            "updated_at",
        ]

        read_only_fields = [
            "id",
            "farmer",
            "farmer_name",
            "image_url",
            "created_at",
            "updated_at",
        ]

    def get_farmer_name(self, obj):
        full_name = obj.farmer.get_full_name().strip()

        if full_name:
            return full_name

        return obj.farmer.username

    def get_image_url(self, obj):
        if not obj.image:
            return None

        try:
            return obj.image.url
        except (ValueError, AttributeError):
            return None
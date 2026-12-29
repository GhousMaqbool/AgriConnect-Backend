from rest_framework import serializers

from .models import Crop


class CropSerializer(serializers.ModelSerializer):
    avg_rating = serializers.FloatField(read_only=True, default=None)
    rating_count = serializers.IntegerField(read_only=True, default=0)
    farmer_name = serializers.SerializerMethodField()
    image_url = serializers.SerializerMethodField()

    class Meta:
        model = Crop

        fields = [
            "id",
            "farmer",
            "farmer_name",
            "avg_rating",
            "rating_count",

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

    def validate(self, attrs):
        quantity = attrs.get('quantity', self.instance.quantity if self.instance else None)
        crop_status = attrs.get('status', self.instance.status if self.instance else 'active')
        if quantity is not None:
            if crop_status == 'active' and quantity <= 0:
                raise serializers.ValidationError({'status': 'Active crops must have positive stock.'})
            if crop_status == 'sold_out' and quantity != 0:
                raise serializers.ValidationError({'status': 'Sold-out crops must have zero stock.'})
        return attrs

    def get_image_url(self, obj):
        if not obj.image:
            return None

        try:
            return obj.image.url
        except (ValueError, AttributeError):
            return None

from decimal import Decimal

from rest_framework import serializers

from .models import Commodity, Mandi, MarketPrice
from .services.price_unit_converter import (
    SUPPORTED_PRICE_UNITS,
)


class CommoditySerializer(serializers.ModelSerializer):
    display_name = serializers.SerializerMethodField()

    class Meta:
        model = Commodity
        fields = [
            "id",
            "code",
            "name",
            "local_name",
            "display_name",
            "amis_commodity_id",
            "is_active",
        ]

    def get_display_name(self, obj):
        if obj.local_name:
            return f"{obj.name} ({obj.local_name})"

        return obj.name


class MandiSerializer(serializers.ModelSerializer):
    class Meta:
        model = Mandi
        fields = [
            "id",
            "name",
            "district",
            "province",
            "normalized_name",
            "is_active",
        ]


class MarketPriceSerializer(serializers.ModelSerializer):
    commodity_code = serializers.CharField(
        source="commodity.code",
        read_only=True,
    )

    commodity_name = serializers.CharField(
        source="commodity.name",
        read_only=True,
    )

    commodity_local_name = serializers.CharField(
        source="commodity.local_name",
        read_only=True,
    )

    mandi_name = serializers.CharField(
        source="mandi.name",
        read_only=True,
    )

    district = serializers.CharField(
        source="mandi.district",
        read_only=True,
    )

    province = serializers.CharField(
        source="mandi.province",
        read_only=True,
    )

    minimum_price_per_40kg = serializers.SerializerMethodField()
    maximum_price_per_40kg = serializers.SerializerMethodField()
    average_price_per_40kg = serializers.SerializerMethodField()

    class Meta:
        model = MarketPrice
        fields = [
            "id",
            "commodity_code",
            "commodity_name",
            "commodity_local_name",
            "mandi_name",
            "district",
            "province",
            "price_date",
            "minimum_price",
            "maximum_price",
            "average_price",
            "minimum_price_per_40kg",
            "maximum_price_per_40kg",
            "average_price_per_40kg",
            "arrival_quantity",
            "price_unit",
            "source",
            "source_url",
            "scraped_at",
        ]

    @staticmethod
    def convert_100kg_to_40kg(value):
        if value is None:
            return None

        converted_value = (
            Decimal(value) / Decimal("100")
        ) * Decimal("40")

        return round(converted_value, 2)

    def get_minimum_price_per_40kg(self, obj):
        return self.convert_100kg_to_40kg(
            obj.minimum_price
        )

    def get_maximum_price_per_40kg(self, obj):
        return self.convert_100kg_to_40kg(
            obj.maximum_price
        )

    def get_average_price_per_40kg(self, obj):
        return self.convert_100kg_to_40kg(
            obj.average_price
        )


class MarketPriceSummarySerializer(serializers.Serializer):
    commodity_code = serializers.CharField()
    commodity_name = serializers.CharField()
    mandi_name = serializers.CharField()
    price_date = serializers.DateField()

    minimum_price_per_100kg = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        allow_null=True,
    )

    maximum_price_per_100kg = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        allow_null=True,
    )

    average_price_per_100kg = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        allow_null=True,
    )

    minimum_price_per_40kg = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        allow_null=True,
    )

    maximum_price_per_40kg = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        allow_null=True,
    )

    average_price_per_40kg = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        allow_null=True,
    )

    trend = serializers.CharField()


class FairPriceAdvisorRequestSerializer(serializers.Serializer):
    """Validate input for the Smart Fair Price Advisor."""

    commodity_id = serializers.PrimaryKeyRelatedField(
        source="commodity",
        queryset=Commodity.objects.filter(is_active=True),
    )
    mandi_id = serializers.PrimaryKeyRelatedField(
        source="mandi",
        queryset=Mandi.objects.filter(is_active=True),
    )
    asking_price = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.01"),
    )
    asking_price_unit = serializers.ChoiceField(
        choices=SUPPORTED_PRICE_UNITS,
    )
    quality_grade = serializers.ChoiceField(
        choices=[
            "A",
            "B",
            "C",
            "damaged",
        ]
    )
    quantity = serializers.DecimalField(
        max_digits=14,
        decimal_places=2,
        min_value=Decimal("0.01"),
    )
    transport_cost_per_unit = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0"),
        default=Decimal("0"),
        required=False,
    )
    transport_cost_unit = serializers.ChoiceField(
        choices=SUPPORTED_PRICE_UNITS,
        required=False,
    )

    def validate(self, attrs):
        """Require transport amount and unit to be supplied together."""

        transport_cost_supplied = (
            "transport_cost_per_unit" in self.initial_data
        )
        transport_unit_supplied = (
            "transport_cost_unit" in self.initial_data
        )

        if transport_cost_supplied and not transport_unit_supplied:
            raise serializers.ValidationError(
                {
                    "transport_cost_unit": (
                        "This field is required when "
                        "transport_cost_per_unit is provided."
                    )
                }
            )

        if transport_unit_supplied and not transport_cost_supplied:
            raise serializers.ValidationError(
                {
                    "transport_cost_per_unit": (
                        "This field is required when "
                        "transport_cost_unit is provided."
                    )
                }
            )

        attrs.setdefault("transport_cost_unit", None)

        return attrs

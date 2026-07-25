from rest_framework import serializers


class PricePredictionRequestSerializer(serializers.Serializer):
    commodity = serializers.CharField()
    mandi = serializers.CharField()
    prediction_days = serializers.IntegerField(
        default=30,
    )

    def validate_prediction_days(self, value):
        if value != 30:
            raise serializers.ValidationError(
                "Only 30-day prediction is currently supported."
            )

        return value

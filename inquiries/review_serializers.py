from rest_framework import serializers

from .models import Review


class ReviewSerializer(serializers.ModelSerializer):
    class Meta:
        model = Review
        fields = [
            'id', 'order', 'buyer', 'farmer', 'rating', 'comment', 'farmer_reply',
            'is_hidden', 'created_at', 'updated_at',
        ]
        read_only_fields = [
            'id', 'order', 'buyer', 'farmer', 'farmer_reply', 'is_hidden',
            'created_at', 'updated_at',
        ]


class ReviewReplySerializer(serializers.Serializer):
    farmer_reply = serializers.CharField(allow_blank=True)


class ReviewVisibilitySerializer(serializers.Serializer):
    is_hidden = serializers.BooleanField()

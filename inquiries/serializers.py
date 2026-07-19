from decimal import Decimal, InvalidOperation

from rest_framework import serializers

from .models import Inquiry


def get_user_display_name(user):
    full_name = user.get_full_name().strip()
    return full_name or user.username


class InquirySerializer(serializers.ModelSerializer):
    crop_name = serializers.CharField(
        source='crop.name',
        read_only=True
    )

    crop_image = serializers.SerializerMethodField()
    image_url = serializers.SerializerMethodField()

    crop_unit = serializers.CharField(
        source='crop.unit',
        read_only=True
    )

    buyer_name = serializers.SerializerMethodField()
    farmer_name = serializers.SerializerMethodField()

    conversation_id = serializers.SerializerMethodField()
    can_chat = serializers.SerializerMethodField()

    class Meta:
        model = Inquiry

        fields = [
            'id',

            'crop',
            'crop_name',
            'crop_image',
            'image_url',
            'crop_unit',

            'buyer',
            'buyer_name',

            'farmer',
            'farmer_name',

            'message',
            'offered_price',
            'quantity_requested',
            'delivery_date',
            'status',

            'conversation_id',
            'can_chat',

            'created_at',
            'updated_at',
        ]

        read_only_fields = [
            'id',
            'buyer',
            'farmer',
            'status',
            'conversation_id',
            'can_chat',
            'created_at',
            'updated_at',
        ]

        extra_kwargs = {
            'message': {
                'required': True,
                'allow_blank': False,
            },
            'offered_price': {
                'required': True,
                'allow_null': False,
            },
            'quantity_requested': {
                'required': True,
                'allow_null': False,
            },
            'delivery_date': {
                'required': False,
                'allow_null': True,
            },
        }

    def get_crop_image_url(self, obj):
        if not obj.crop.image:
            return ''

        try:
            image_url = obj.crop.image.url
        except (ValueError, AttributeError):
            return ''

        request = self.context.get('request')

        if request and image_url.startswith('/'):
            return request.build_absolute_uri(image_url)

        return image_url

    def get_crop_image(self, obj):
        return self.get_crop_image_url(obj)

    def get_image_url(self, obj):
        return self.get_crop_image_url(obj)

    def get_buyer_name(self, obj):
        return get_user_display_name(obj.buyer)

    def get_farmer_name(self, obj):
        return get_user_display_name(obj.farmer)

    def get_conversation_id(self, obj):
        try:
            return obj.conversation.id
        except Inquiry.conversation.RelatedObjectDoesNotExist:
            return None

    def get_can_chat(self, obj):
        if obj.status != 'accepted':
            return False

        try:
            return obj.conversation is not None
        except Inquiry.conversation.RelatedObjectDoesNotExist:
            return False

    def validate_message(self, value):
        value = value.strip()

        if not value:
            raise serializers.ValidationError(
                'Inquiry message is required.'
            )

        return value

    def validate_offered_price(self, value):
        if value is None or value <= Decimal('0'):
            raise serializers.ValidationError(
                'Offered price must be greater than zero.'
            )

        return value

    def validate_quantity_requested(self, value):
        if value is None or value <= Decimal('0'):
            raise serializers.ValidationError(
                'Requested quantity must be greater than zero.'
            )

        return value

    def validate(self, attrs):
        request = self.context.get('request')
        crop = attrs.get('crop')
        quantity_requested = attrs.get('quantity_requested')

        if request is None or crop is None:
            return attrs

        buyer = request.user

        if crop.status != 'active':
            raise serializers.ValidationError({
                'crop': 'This crop is not currently active.'
            })

        if crop.farmer_id == buyer.id:
            raise serializers.ValidationError({
                'crop': 'You cannot send an inquiry for your own crop.'
            })

        if quantity_requested is not None:
            try:
                available_quantity = Decimal(str(crop.quantity))

                if quantity_requested > available_quantity:
                    raise serializers.ValidationError({
                        'quantity_requested': (
                            f'Only {available_quantity} '
                            f'{crop.unit} is available.'
                        )
                    })
            except (InvalidOperation, TypeError, ValueError):
                pass

        pending_inquiry_exists = Inquiry.objects.filter(
            crop=crop,
            buyer=buyer,
            status='pending'
        ).exists()

        if pending_inquiry_exists:
            raise serializers.ValidationError({
                'crop': (
                    'You already have a pending inquiry for this crop.'
                )
            })

        return attrs
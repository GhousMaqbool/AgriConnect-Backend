from decimal import Decimal, InvalidOperation

from rest_framework import serializers

from .models import Inquiry, Order, OrderStatusHistory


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
    order_id = serializers.SerializerMethodField()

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
            'order_id',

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
            'order_id',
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
        from chat.models import Conversation

        return Conversation.objects.filter(
            buyer=obj.buyer,
            farmer=obj.farmer,
        ).values_list('id', flat=True).first()

    def get_can_chat(self, obj):
        if obj.status not in {'accepted', 'completed'}:
            return False

        return self.get_conversation_id(obj) is not None

    def get_order_id(self, obj):
        try:
            return obj.order.id
        except Inquiry.order.RelatedObjectDoesNotExist:
            return None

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


class OrderStatusHistorySerializer(serializers.ModelSerializer):
    changed_by_name = serializers.SerializerMethodField()

    class Meta:
        model = OrderStatusHistory
        fields = [
            'status',
            'note',
            'changed_by_name',
            'timestamp',
        ]

    def get_changed_by_name(self, obj):
        return get_user_display_name(obj.changed_by)


class OrderSerializer(serializers.ModelSerializer):
    crop = serializers.SerializerMethodField()
    buyer = serializers.SerializerMethodField()
    farmer = serializers.SerializerMethodField()
    inquiry_id = serializers.IntegerField(source='inquiry.id', read_only=True)
    inquiry_status = serializers.CharField(source='inquiry.status', read_only=True)
    history = OrderStatusHistorySerializer(many=True, read_only=True)

    class Meta:
        model = Order
        fields = [
            'id',
            'status',
            'quantity',
            'price_per_unit',
            'total_price',
            'delivery_address',
            'delivery_date',
            'payment_method',
            'crop',
            'buyer',
            'farmer',
            'inquiry_id',
            'inquiry_status',
            'created_at',
            'history',
        ]

    def get_crop(self, obj):
        image = None

        if obj.crop.image:
            try:
                image = obj.crop.image.url
            except (ValueError, AttributeError):
                image = None

        return {
            'id': obj.crop.id,
            'name': obj.crop.name,
            'image': image,
        }

    def get_buyer(self, obj):
        return {
            'id': obj.buyer.id,
            'name': get_user_display_name(obj.buyer),
        }

    def get_farmer(self, obj):
        return {
            'id': obj.farmer.id,
            'name': get_user_display_name(obj.farmer),
        }

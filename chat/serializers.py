from rest_framework import serializers

from .models import Conversation, Message


def get_user_display_name(user):
    """
    User ka full name return karta hai.
    Full name missing ho to username fallback hota hai.
    """
    full_name = user.get_full_name().strip()
    return full_name or user.username


def get_user_role(user):
    if hasattr(user, 'profile'):
        return user.profile.role

    return None


class MessageSerializer(serializers.ModelSerializer):
    sender_name = serializers.SerializerMethodField()
    sender_role = serializers.SerializerMethodField()

    class Meta:
        model = Message

        fields = [
            'id',
            'sender',
            'sender_name',
            'sender_role',
            'text',
            'is_read',
            'created_at',
        ]

        read_only_fields = [
            'id',
            'sender',
            'sender_name',
            'sender_role',
            'is_read',
            'created_at',
        ]

    def get_sender_name(self, obj):
        return get_user_display_name(obj.sender)

    def get_sender_role(self, obj):
        return get_user_role(obj.sender)


class ConversationSerializer(serializers.ModelSerializer):
    buyer_name = serializers.SerializerMethodField()
    farmer_name = serializers.SerializerMethodField()

    other_user_id = serializers.SerializerMethodField()
    other_user_name = serializers.SerializerMethodField()
    other_user_role = serializers.SerializerMethodField()

    crop_id = serializers.SerializerMethodField()
    crop_name = serializers.SerializerMethodField()
    inquiry_status = serializers.SerializerMethodField()

    last_message = serializers.SerializerMethodField()
    last_message_at = serializers.SerializerMethodField()
    unread_count = serializers.SerializerMethodField()

    class Meta:
        model = Conversation

        fields = [
            'id',

            'inquiry',
            'inquiry_status',

            'crop_id',
            'crop_name',

            'buyer',
            'buyer_name',

            'farmer',
            'farmer_name',

            'other_user_id',
            'other_user_name',
            'other_user_role',

            'last_message',
            'last_message_at',
            'unread_count',

            'created_at',
        ]

        read_only_fields = [
            'id',
            'inquiry',
            'inquiry_status',
            'crop_id',
            'crop_name',
            'buyer',
            'buyer_name',
            'farmer',
            'farmer_name',
            'other_user_id',
            'other_user_name',
            'other_user_role',
            'last_message',
            'last_message_at',
            'unread_count',
            'created_at',
        ]

    def get_buyer_name(self, obj):
        return get_user_display_name(obj.buyer)

    def get_crop_id(self, obj):
        return obj.inquiry.crop_id if obj.inquiry else None

    def get_crop_name(self, obj):
        return obj.inquiry.crop.name if obj.inquiry else None

    def get_inquiry_status(self, obj):
        return obj.inquiry.status if obj.inquiry else None

    def get_farmer_name(self, obj):
        return get_user_display_name(obj.farmer)

    def get_other_user(self, obj):
        request = self.context.get('request')

        if request and request.user == obj.buyer:
            return obj.farmer

        if request and request.user == obj.farmer:
            return obj.buyer

        return None

    def get_other_user_id(self, obj):
        other_user = self.get_other_user(obj)

        if other_user:
            return other_user.id

        return None

    def get_other_user_name(self, obj):
        other_user = self.get_other_user(obj)

        if other_user:
            return get_user_display_name(other_user)

        return None

    def get_other_user_role(self, obj):
        other_user = self.get_other_user(obj)

        if other_user:
            return get_user_role(other_user)

        return None

    def get_last_message_object(self, obj):
        prefetched_messages = getattr(
            obj,
            '_prefetched_objects_cache',
            {}
        ).get('messages')

        if prefetched_messages is not None:
            if not prefetched_messages:
                return None

            return max(
                prefetched_messages,
                key=lambda message: message.created_at
            )

        return obj.messages.order_by('-created_at').first()

    def get_last_message(self, obj):
        last_message = self.get_last_message_object(obj)

        if last_message:
            return last_message.text

        return None

    def get_last_message_at(self, obj):
        last_message = self.get_last_message_object(obj)

        if last_message:
            return last_message.created_at

        return None

    def get_unread_count(self, obj):
        request = self.context.get('request')

        if not request:
            return 0

        prefetched_messages = getattr(
            obj,
            '_prefetched_objects_cache',
            {}
        ).get('messages')

        if prefetched_messages is not None:
            return sum(
                1
                for message in prefetched_messages
                if (
                    not message.is_read
                    and message.sender_id != request.user.id
                )
            )

        return obj.messages.filter(
            is_read=False
        ).exclude(
            sender=request.user
        ).count()

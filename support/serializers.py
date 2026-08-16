from rest_framework import serializers

from .models import SupportTicket


class SupportTicketSerializer(serializers.ModelSerializer):
    user_name = serializers.SerializerMethodField()
    user_role = serializers.SerializerMethodField()
    status_display = serializers.CharField(
        source="get_status_display",
        read_only=True,
    )

    class Meta:
        model = SupportTicket
        fields = [
            "id",
            "user_name",
            "user_role",
            "message",
            "status",
            "status_display",
            "created_at",
            "updated_at",
            "resolved_at",
        ]
        read_only_fields = [
            "id",
            "user_name",
            "user_role",
            "status",
            "status_display",
            "created_at",
            "updated_at",
            "resolved_at",
        ]

    def get_user_name(self, obj):
        user = obj.user

        if hasattr(user, "get_full_name"):
            full_name = user.get_full_name().strip()

            if full_name:
                return full_name

        return getattr(user, "email", str(user))

    def get_user_role(self, obj):
        user = obj.user

        # Existing project user model ke possible role fields
        role = getattr(user, "role", None)

        if role:
            return str(role)

        return None
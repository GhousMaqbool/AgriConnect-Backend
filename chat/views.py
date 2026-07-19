from django.db.models import Q

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from inquiries.models import Inquiry
from notifications_app.models import Notification

from .models import Conversation, Message
from .serializers import (
    ConversationSerializer,
    MessageSerializer,
    get_user_display_name,
)


class ConversationViewSet(viewsets.ModelViewSet):
    serializer_class = ConversationSerializer
    permission_classes = [IsAuthenticated]

    http_method_names = [
        'get',
        'post',
        'head',
        'options',
    ]

    def get_queryset(self):
        user = self.request.user

        return (
            Conversation.objects
            .filter(
                Q(buyer=user) | Q(farmer=user)
            )
            .select_related(
                'inquiry',
                'inquiry__crop',
                'buyer',
                'buyer__profile',
                'farmer',
                'farmer__profile',
            )
            .prefetch_related(
                'messages',
                'messages__sender',
                'messages__sender__profile',
            )
            .distinct()
        )

    def create(self, request, *args, **kwargs):
        """
        Backward compatibility ke liye endpoint available hai.

        Normally conversation inquiry accept hote hi automatically
        create ho jayegi. Agar purani accepted inquiry ki conversation
        missing ho to ye endpoint usay create kar sakta hai.
        """
        inquiry_id = request.data.get('inquiry')

        if not inquiry_id:
            return Response(
                {
                    "inquiry": ["Inquiry ID is required."]
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            inquiry = Inquiry.objects.select_related(
                'buyer',
                'farmer',
                'crop',
            ).get(
                id=inquiry_id,
                status='accepted'
            )
        except (Inquiry.DoesNotExist, ValueError, TypeError):
            return Response(
                {
                    "error": "Accepted inquiry not found."
                },
                status=status.HTTP_404_NOT_FOUND
            )

        if request.user not in [inquiry.buyer, inquiry.farmer]:
            return Response(
                {
                    "error": (
                        "You are not allowed to create a chat "
                        "for this inquiry."
                    )
                },
                status=status.HTTP_403_FORBIDDEN
            )

        conversation, created = Conversation.objects.get_or_create(
            inquiry=inquiry,
            defaults={
                'buyer': inquiry.buyer,
                'farmer': inquiry.farmer,
            }
        )

        serializer = self.get_serializer(conversation)

        return Response(
            {
                "message": (
                    "Conversation created successfully."
                    if created
                    else "Conversation already exists."
                ),
                "data": serializer.data
            },
            status=(
                status.HTTP_201_CREATED
                if created
                else status.HTTP_200_OK
            )
        )

    @action(
        detail=True,
        methods=['get', 'post'],
        url_path='messages'
    )
    def messages(self, request, pk=None):
        conversation = self.get_object()

        if request.user not in [
            conversation.buyer,
            conversation.farmer,
        ]:
            return Response(
                {
                    "error": (
                        "You are not allowed to access this chat."
                    )
                },
                status=status.HTTP_403_FORBIDDEN
            )

        if request.method == 'GET':
            # Doosre participant ke unread messages ko read mark karo.
            conversation.messages.filter(
                is_read=False
            ).exclude(
                sender=request.user
            ).update(
                is_read=True
            )

            messages = (
                conversation.messages
                .select_related(
                    'sender',
                    'sender__profile',
                )
                .order_by('created_at')
            )

            serializer = MessageSerializer(
                messages,
                many=True,
                context={
                    'request': request
                }
            )

            return Response(
                serializer.data,
                status=status.HTTP_200_OK
            )

        text = request.data.get('text', '').strip()

        if not text:
            return Response(
                {
                    "text": ["Message text is required."]
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        if len(text) > 5000:
            return Response(
                {
                    "text": [
                        "Message cannot contain more than 5000 characters."
                    ]
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        message = Message.objects.create(
            conversation=conversation,
            sender=request.user,
            text=text
        )

        receiver = (
            conversation.farmer
            if request.user == conversation.buyer
            else conversation.buyer
        )

        sender_name = get_user_display_name(request.user)

        Notification.objects.create(
            user=receiver,
            title="New Chat Message",
            message=f"{sender_name} sent you a message."
        )

        serializer = MessageSerializer(
            message,
            context={
                'request': request
            }
        )

        return Response(
            {
                "message": "Message sent successfully.",
                "data": serializer.data
            },
            status=status.HTTP_201_CREATED
        )

    def update(self, request, *args, **kwargs):
        return Response(
            {
                "error": "Updating conversations is not allowed."
            },
            status=status.HTTP_405_METHOD_NOT_ALLOWED
        )

    def partial_update(self, request, *args, **kwargs):
        return Response(
            {
                "error": "Updating conversations is not allowed."
            },
            status=status.HTTP_405_METHOD_NOT_ALLOWED
        )

    def destroy(self, request, *args, **kwargs):
        return Response(
            {
                "error": "Deleting conversations is not allowed."
            },
            status=status.HTTP_405_METHOD_NOT_ALLOWED
        )
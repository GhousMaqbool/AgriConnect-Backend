from django.db import transaction

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from crops.models import Crop
from notifications_app.models import Notification

from .models import Inquiry
from .serializers import InquirySerializer, get_user_display_name


class InquiryViewSet(viewsets.ModelViewSet):
    serializer_class = InquirySerializer
    permission_classes = [IsAuthenticated]

    http_method_names = [
        'get',
        'post',
        'patch',
        'head',
        'options',
    ]

    def get_queryset(self):
        user = self.request.user

        queryset = Inquiry.objects.select_related(
            'crop',
            'buyer',
            'farmer',
        )

        if hasattr(user, 'profile') and user.profile.role == 'farmer':
            return queryset.filter(farmer=user)

        if hasattr(user, 'profile') and user.profile.role == 'buyer':
            return queryset.filter(buyer=user)

        return queryset.none()

    def create(self, request, *args, **kwargs):
        if (
            not hasattr(request.user, 'profile')
            or request.user.profile.role != 'buyer'
        ):
            return Response(
                {
                    "error": "Only buyers can send inquiries."
                },
                status=status.HTTP_403_FORBIDDEN
            )

        crop_id = request.data.get('crop')

        if not crop_id:
            return Response(
                {
                    "crop": ["Crop ID is required."]
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            crop = Crop.objects.select_related('farmer').get(
                id=crop_id,
                status='active'
            )
        except (Crop.DoesNotExist, ValueError, TypeError):
            return Response(
                {
                    "error": "Crop not found or not active."
                },
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            inquiry = serializer.save(
                buyer=request.user,
                farmer=crop.farmer,
                crop=crop
            )

            buyer_name = get_user_display_name(request.user)

            Notification.objects.create(
                user=crop.farmer,
                notification_type='inquiry',
                related_id=inquiry.id,
                title="New Inquiry Received",
                message=(
                    f"{buyer_name} sent an inquiry "
                    f"for {crop.name}."
                )
            )

        return Response(
            {
                "message": "Inquiry sent successfully.",
                "data": self.get_serializer(inquiry).data
            },
            status=status.HTTP_201_CREATED
        )

    @action(
        detail=True,
        methods=['patch'],
        url_path='accept'
    )
    def accept_inquiry(self, request, pk=None):
        inquiry = self.get_object()

        if request.user != inquiry.farmer:
            return Response(
                {
                    "error": (
                        "Only the crop farmer can accept this inquiry."
                    )
                },
                status=status.HTTP_403_FORBIDDEN
            )

        if inquiry.status != 'pending':
            return Response(
                {
                    "error": (
                        "Only pending inquiries can be accepted."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        from chat.models import Conversation

        with transaction.atomic():
            inquiry.status = 'accepted'
            inquiry.save(
                update_fields=[
                    'status',
                    'updated_at',
                ]
            )

            conversation, conversation_created = (
                Conversation.objects.get_or_create(
                    inquiry=inquiry,
                    defaults={
                        'buyer': inquiry.buyer,
                        'farmer': inquiry.farmer,
                    }
                )
            )

            farmer_name = get_user_display_name(inquiry.farmer)

            Notification.objects.create(
                user=inquiry.buyer,
                notification_type='inquiry',
                related_id=inquiry.id,
                title="Inquiry Accepted",
                message=(
                    f"{farmer_name} accepted your inquiry "
                    f"for {inquiry.crop.name}."
                )
            )

        serializer = self.get_serializer(inquiry)

        return Response(
            {
                "message": "Inquiry accepted successfully.",
                "conversation_id": conversation.id,
                "conversation_created": conversation_created,
                "data": serializer.data
            },
            status=status.HTTP_200_OK
        )

    @action(
        detail=True,
        methods=['patch'],
        url_path='reject'
    )
    def reject_inquiry(self, request, pk=None):
        inquiry = self.get_object()

        if request.user != inquiry.farmer:
            return Response(
                {
                    "error": (
                        "Only the crop farmer can reject this inquiry."
                    )
                },
                status=status.HTTP_403_FORBIDDEN
            )

        if inquiry.status != 'pending':
            return Response(
                {
                    "error": (
                        "Only pending inquiries can be rejected."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        with transaction.atomic():
            inquiry.status = 'rejected'
            inquiry.save(
                update_fields=[
                    'status',
                    'updated_at',
                ]
            )

            farmer_name = get_user_display_name(inquiry.farmer)

            Notification.objects.create(
                user=inquiry.buyer,
                notification_type='inquiry',
                related_id=inquiry.id,
                title="Inquiry Rejected",
                message=(
                    f"{farmer_name} rejected your inquiry "
                    f"for {inquiry.crop.name}."
                )
            )

        serializer = self.get_serializer(inquiry)

        return Response(
            {
                "message": "Inquiry rejected successfully.",
                "data": serializer.data
            },
            status=status.HTTP_200_OK
        )

    def update(self, request, *args, **kwargs):
        return Response(
            {
                "error": (
                    "Direct inquiry updates are not allowed."
                )
            },
            status=status.HTTP_405_METHOD_NOT_ALLOWED
        )

    def partial_update(self, request, *args, **kwargs):
        return Response(
            {
                "error": (
                    "Direct inquiry updates are not allowed. "
                    "Use the accept or reject endpoint."
                )
            },
            status=status.HTTP_405_METHOD_NOT_ALLOWED
        )

    def destroy(self, request, *args, **kwargs):
        return Response(
            {
                "error": "Deleting inquiries is not allowed."
            },
            status=status.HTTP_405_METHOD_NOT_ALLOWED
        )

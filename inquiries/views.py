from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from crops.models import Crop
from notifications_app.models import Notification

from .models import Inquiry, Order, OrderStatusHistory
from .serializers import (
    InquirySerializer,
    OrderSerializer,
    get_user_display_name,
)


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

        try:
            with transaction.atomic():
                crop = Crop.objects.select_for_update().filter(pk=crop.pk, status='active').first()
                if crop is None:
                    return Response({'error': 'Crop not found or not active.'}, status=status.HTTP_404_NOT_FOUND)
                serializer = self.get_serializer(data=request.data)
                serializer.is_valid(raise_exception=True)
                inquiry = serializer.save(buyer=request.user, farmer=crop.farmer, crop=crop)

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
        except IntegrityError as error:
            if getattr(getattr(error.__cause__, 'diag', None), 'constraint_name', None) == 'unique_pending_inquiry_buyer_crop':
                return Response(
                    {'crop': ['You already have a pending inquiry for this crop.']},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            raise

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
        self.get_object()

        with transaction.atomic():
            inquiry = get_object_or_404(
                self.get_queryset().select_related(None).select_for_update(), pk=pk,
            )
            if request.user.id != inquiry.farmer_id:
                return Response(
                    {"error": "Only the crop farmer can accept this inquiry."},
                    status=status.HTTP_403_FORBIDDEN,
                )
            if inquiry.status != 'pending':
                return Response(
                    {"error": "Only pending inquiries can be accepted."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if Order.objects.filter(inquiry=inquiry).exists():
                return Response(
                    {"error": "An order already exists for this inquiry."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            crop = get_object_or_404(
                Crop.objects.select_for_update(), pk=inquiry.crop_id,
            )
            if crop.farmer_id != request.user.id:
                return Response(
                    {"error": "Only the crop farmer can accept this inquiry."},
                    status=status.HTTP_403_FORBIDDEN,
                )

            try:
                available_quantity = Decimal(str(crop.quantity))
                requested_quantity = Decimal(
                    str(inquiry.quantity_requested)
                )
            except (InvalidOperation, TypeError, ValueError):
                return Response(
                    {
                        "error": "Inquiry quantity is invalid."
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )

            if requested_quantity <= 0 or (
                available_quantity < requested_quantity
            ):
                return Response(
                    {
                        "error": "Crop stock is too low."
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )

            crop.quantity = available_quantity - requested_quantity

            if crop.quantity == 0:
                crop.status = 'sold_out'

            crop.save(
                update_fields=[
                    'quantity',
                    'status',
                    'updated_at',
                ]
            )

            inquiry.status = 'accepted'
            inquiry.save(
                update_fields=[
                    'status',
                    'updated_at',
                ]
            )

            from chat.models import Message, get_or_create_conversation

            conversation, conversation_created = get_or_create_conversation(
                inquiry.buyer,
                inquiry.farmer,
                inquiry=inquiry,
            )

            order = Order.objects.create(
                inquiry=inquiry,
                crop=crop,
                buyer=inquiry.buyer,
                farmer=inquiry.farmer,
                quantity=requested_quantity,
                price_per_unit=inquiry.offered_price,
                delivery_date=inquiry.delivery_date,
                total_price=(
                    requested_quantity * inquiry.offered_price
                ),
            )

            OrderStatusHistory.objects.create(
                order=order,
                status='confirmed',
                changed_by=inquiry.farmer,
            )

            Message.objects.create(
                conversation=conversation,
                sender=inquiry.farmer,
                text=(
                    f"Order #{order.id} confirmed: {crop.name} "
                    f"{order.quantity} {crop.unit}"
                ),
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
                "order_id": order.id,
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
        self.get_object()

        with transaction.atomic():
            inquiry = get_object_or_404(
                self.get_queryset().select_related(None).select_for_update(), pk=pk,
            )
            if request.user.id != inquiry.farmer_id:
                return Response(
                    {"error": "Only the crop farmer can reject this inquiry."},
                    status=status.HTTP_403_FORBIDDEN,
                )
            if inquiry.status != 'pending':
                return Response(
                    {"error": "Only pending inquiries can be rejected."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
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


class FarmerDashboardStatsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if (
            not hasattr(request.user, 'profile')
            or request.user.profile.role != 'farmer'
        ):
            return Response(
                {
                    'error': 'Only farmers can view dashboard statistics.'
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        return Response({
            'active_crops': Crop.objects.filter(
                farmer=request.user,
                status='active',
                quantity__gt=0,
            ).count(),
            'pending_inquiries': Inquiry.objects.filter(
                crop__farmer=request.user,
                status='pending',
            ).count(),
            'active_orders': Order.objects.filter(
                farmer=request.user,
                status__in=['confirmed', 'ready', 'delivered'],
            ).count(),
        })


def _order_queryset():
    return Order.objects.select_related(
        'inquiry',
        'crop',
        'buyer',
        'farmer',
        'cancelled_by',
    ).prefetch_related(
        'history__changed_by',
    )


def _user_role(user):
    if not hasattr(user, 'profile'):
        return None
    return user.profile.role


def _notify_order_status(order, status_value, changed_by):
    if changed_by == order.farmer:
        recipient = order.buyer
    else:
        recipient = order.farmer

    Notification.objects.create(
        user=recipient,
        notification_type='system',
        related_id=order.id,
        title="Order Status Updated",
        message=(
            f"Order #{order.id} status changed to "
            f"{status_value}."
        ),
    )


def _save_order_status(order, status_value, changed_by, note=''):
    order.status = status_value
    order.save(update_fields=['status', 'updated_at'])

    OrderStatusHistory.objects.create(
        order=order,
        status=status_value,
        changed_by=changed_by,
        note=note,
    )

    _notify_order_status(order, status_value, changed_by)


class OrderListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        queryset = _order_queryset().filter(
            Q(buyer=request.user) | Q(farmer=request.user)
        )

        status_value = request.query_params.get('status')

        if status_value:
            queryset = queryset.filter(status=status_value)

        serializer = OrderSerializer(
            queryset,
            many=True,
            context={'request': request},
        )

        return Response(serializer.data)


class OrderDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, order_id):
        order = get_object_or_404(
            _order_queryset().filter(
                Q(buyer=request.user) | Q(farmer=request.user)
            ),
            pk=order_id,
        )

        serializer = OrderSerializer(
            order,
            context={'request': request},
        )

        return Response(serializer.data)


class OrderStatusView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, order_id):
        status_value = request.data.get('status')
        note = request.data.get('note', '')

        if status_value not in {
            choice[0] for choice in Order.STATUS_CHOICES
        }:
            return Response(
                {
                    "error": "Invalid order status."
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        if not isinstance(note, str):
            return Response(
                {
                    "error": "Note must be a string."
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        role = _user_role(request.user)

        if role not in {'farmer', 'buyer'}:
            return Response(
                {
                    "error": "Only farmers and buyers can update orders."
                },
                status=status.HTTP_403_FORBIDDEN
            )

        if status_value in {'ready', 'delivered'}:
            if role != 'farmer':
                return Response(
                    {
                        "error": "Only farmers can set this status."
                    },
                    status=status.HTTP_403_FORBIDDEN
                )
        elif status_value == 'completed':
            if role != 'buyer':
                return Response(
                    {
                        "error": "Only buyers can complete this order."
                    },
                    status=status.HTTP_403_FORBIDDEN
                )
        elif status_value == 'cancelled':
            return Response(
                {
                    "error": "Use the cancel endpoint."
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        with transaction.atomic():
            order = get_object_or_404(
                Order.objects.select_for_update().filter(
                    Q(buyer=request.user) | Q(farmer=request.user)
                ),
                pk=order_id,
            )

            if (
                status_value in {'ready', 'delivered'}
                and request.user != order.farmer
            ) or (
                status_value == 'completed'
                and request.user != order.buyer
            ):
                return Response(
                    {
                        "error": "Only the order party can set this status."
                    },
                    status=status.HTTP_403_FORBIDDEN
                )

            allowed_transitions = {
                'confirmed': {'ready'},
                'ready': {'delivered'},
                'delivered': {'completed'},
            }

            if status_value not in allowed_transitions.get(
                order.status,
                set(),
            ):
                return Response(
                    {
                        "error": "Invalid order status transition."
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )

            if status_value == 'completed':
                inquiry = Inquiry.objects.select_for_update().get(pk=order.inquiry_id)
                if (
                    inquiry.status != 'accepted'
                    or inquiry.buyer_id != order.buyer_id
                    or inquiry.farmer_id != order.farmer_id
                    or inquiry.crop_id != order.crop_id
                ):
                    return Response(
                        {"error": "The linked inquiry is inconsistent with this order."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                inquiry.status = 'completed'
                inquiry.save(update_fields=['status', 'updated_at'])

            _save_order_status(
                order,
                status_value,
                request.user,
                note,
            )

            # Snapshot this transition before another request can advance the order.
            data = OrderSerializer(
                _order_queryset().get(pk=order.pk),
                context={'request': request},
            ).data

        return Response(data)


class OrderCancelView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, order_id):
        reason = request.data.get('reason')

        if not isinstance(reason, str) or not reason.strip():
            return Response(
                {
                    "error": "Cancellation reason is required."
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        role = _user_role(request.user)

        if role not in {'farmer', 'buyer'}:
            return Response(
                {
                    "error": "Only farmers and buyers can cancel orders."
                },
                status=status.HTTP_403_FORBIDDEN
            )

        with transaction.atomic():
            order = get_object_or_404(
                Order.objects.select_for_update().select_related(
                    'crop',
                ).filter(
                    Q(buyer=request.user) | Q(farmer=request.user)
                ),
                pk=order_id,
            )

            if (
                role == 'farmer'
                and request.user != order.farmer
            ) or (
                role == 'buyer'
                and request.user != order.buyer
            ):
                return Response(
                    {
                        "error": "Only the order party can cancel it."
                    },
                    status=status.HTTP_403_FORBIDDEN
                )

            if order.status not in {'confirmed', 'ready'}:
                return Response(
                    {
                        "error": "This order cannot be cancelled."
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )

            crop = Crop.objects.select_for_update().get(
                pk=order.crop_id
            )
            crop.quantity += order.quantity

            if crop.status == 'sold_out':
                crop.status = 'active'

            crop.save(
                update_fields=[
                    'quantity',
                    'status',
                    'updated_at',
                ]
            )

            order.cancel_reason = reason.strip()
            order.cancelled_by = request.user
            order.status = 'cancelled'
            order.save(
                update_fields=[
                    'cancel_reason',
                    'cancelled_by',
                    'status',
                    'updated_at',
                ]
            )

            OrderStatusHistory.objects.create(
                order=order,
                status='cancelled',
                changed_by=request.user,
                note=reason.strip(),
            )

            _notify_order_status(order, 'cancelled', request.user)

        serializer = OrderSerializer(
            get_object_or_404(
                _order_queryset().filter(
                    Q(buyer=request.user) | Q(farmer=request.user)
                ),
                pk=order_id,
            ),
            context={'request': request},
        )

        return Response(serializer.data)

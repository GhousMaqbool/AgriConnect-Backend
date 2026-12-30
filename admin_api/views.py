from decimal import Decimal

from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Avg, Count, Q
from django.db.models.functions import TruncMonth
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.generics import RetrieveUpdateAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from chat.models import Conversation
from crops.models import Crop
from inquiries.models import Inquiry, Order
from inquiries.serializers import OrderSerializer
from support.models import SupportTicket
from support.serializers import SupportTicketSerializer

from .filters import (
    date_range,
    parse_boolean,
    parse_choice,
    parse_integer_id,
    parse_ordering,
)
from .pagination import AdminPagination
from .permissions import IsStaffAdmin
from .serializers import (
    AdminCropSerializer,
    AdminInquirySerializer,
    AdminProfileSerializer,
    AdminUserSerializer,
    CropStatusUpdateSerializer,
    RecentCropSerializer,
    RecentInquirySerializer,
    RecentUserSerializer,
    UserStatusUpdateSerializer,
)


class AdminProfileView(RetrieveUpdateAPIView):
    serializer_class = AdminProfileSerializer
    permission_classes = [IsAuthenticated, IsStaffAdmin]
    http_method_names = ["get", "patch", "head", "options"]

    def get_object(self):
        return User.objects.select_related("profile").get(pk=self.request.user.pk)


class AdminAPIView(APIView):
    permission_classes = [IsAuthenticated, IsStaffAdmin]


def user_queryset():
    return User.objects.select_related("profile").annotate(
        crop_count=Count("crops", distinct=True),
        buyer_inquiry_count=Count("buyer_inquiries", distinct=True),
        farmer_inquiry_count=Count("farmer_inquiries", distinct=True),
        notification_count=Count("notifications", distinct=True),
    )


def crop_queryset():
    return Crop.objects.select_related("farmer", "farmer__profile").prefetch_related('images').annotate(
        inquiry_count=Count("inquiries", distinct=True),
        pending_inquiry_count=Count("inquiries", filter=Q(inquiries__status="pending"), distinct=True),
        accepted_inquiry_count=Count("inquiries", filter=Q(inquiries__status="accepted"), distinct=True),
        rejected_inquiry_count=Count("inquiries", filter=Q(inquiries__status="rejected"), distinct=True),
        completed_inquiry_count=Count("inquiries", filter=Q(inquiries__status="completed"), distinct=True),
    )


def inquiry_queryset():
    return Inquiry.objects.select_related(
        "crop", "buyer", "buyer__profile", "farmer", "farmer__profile", "conversation"
    ).annotate(message_count=Count("conversation__messages", distinct=True))


def support_ticket_queryset():
    return SupportTicket.objects.select_related(
        "user",
        "user__profile",
    )


def paginate(request, queryset, serializer_class):
    paginator = AdminPagination()
    page = paginator.paginate_queryset(queryset, request)
    serializer = serializer_class(page, many=True, context={"request": request})
    return paginator.get_paginated_response(serializer.data)


class DashboardView(AdminAPIView):
    def get(self, request):
        user_counts = User.objects.aggregate(
            total=Count("id"),
            active=Count("id", filter=Q(is_active=True)),
            inactive=Count("id", filter=Q(is_active=False)),
            verified=Count("id", filter=Q(profile__is_email_verified=True)),
            farmers=Count("id", filter=Q(profile__role="farmer")),
            buyers=Count("id", filter=Q(profile__role="buyer")),
            admins=Count("id", filter=Q(profile__role="admin")),
        )
        crop_counts = Crop.objects.aggregate(
            total=Count("id"),
            active=Count("id", filter=Q(status="active")),
            sold_out=Count("id", filter=Q(status="sold_out")),
            draft=Count("id", filter=Q(status="draft")),
        )
        inquiry_counts = Inquiry.objects.aggregate(
            total=Count("id"),
            pending=Count("id", filter=Q(status="pending")),
            accepted=Count("id", filter=Q(status="accepted")),
            rejected=Count("id", filter=Q(status="rejected")),
            completed=Count("id", filter=Q(status="completed")),
        )
        order_counts = Order.objects.aggregate(
            total=Count("id"),
            completed=Count("id", filter=Q(status="completed")),
        )
        recent_users = User.objects.select_related("profile").order_by("-date_joined")[:5]
        recent_crops = Crop.objects.select_related("farmer", "farmer__profile").order_by("-created_at")[:5]
        recent_inquiries = Inquiry.objects.select_related(
            "crop", "buyer", "buyer__profile", "farmer", "farmer__profile"
        ).order_by("-created_at")[:5]
        return Response(
            {
                "users": user_counts,
                "crops": crop_counts,
                "inquiries": inquiry_counts,
                "total_orders": order_counts["total"],
                "completed_orders": order_counts["completed"],
                "recent_activity": {
                    "users": RecentUserSerializer(recent_users, many=True).data,
                    "crops": RecentCropSerializer(recent_crops, many=True, context={"request": request}).data,
                    "inquiries": RecentInquirySerializer(recent_inquiries, many=True).data,
                },
            }
        )


class UserListView(AdminAPIView):
    def get(self, request):
        queryset = user_queryset()
        params = request.query_params
        search = params.get("search")
        if search:
            queryset = queryset.filter(
                Q(username__icontains=search) | Q(email__icontains=search)
                | Q(first_name__icontains=search) | Q(last_name__icontains=search)
            )
        role = parse_choice(params.get("role"), "role", {"farmer", "buyer", "admin"})
        if role:
            queryset = queryset.filter(profile__role=role)
        is_active = parse_boolean(params.get("is_active"), "is_active")
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active)
        is_verified = parse_boolean(params.get("is_verified"), "is_verified")
        if is_verified is not None:
            queryset = queryset.filter(profile__is_email_verified=is_verified)
        date_from, date_to = date_range(params)
        if date_from:
            queryset = queryset.filter(date_joined__date__gte=date_from)
        if date_to:
            queryset = queryset.filter(date_joined__date__lte=date_to)
        ordering = parse_ordering(
            params.get("ordering"), {"date_joined", "username", "email", "last_login"}, "-date_joined"
        )
        return paginate(request, queryset.order_by(ordering, "id"), AdminUserSerializer)


class UserDetailView(AdminAPIView):
    def get(self, request, user_id):
        user = get_object_or_404(user_queryset(), pk=user_id)
        return Response(AdminUserSerializer(user).data)

    def delete(self, request, user_id):
        with transaction.atomic():
            user = get_object_or_404(User.objects.select_for_update(), pk=user_id)
            if user == request.user:
                return Response({"detail": "You cannot delete your own account."}, status=status.HTTP_400_BAD_REQUEST)
            if user.is_staff and user.is_active and _active_staff_count() <= 1:
                return Response({"detail": "The last active staff administrator cannot be deleted."}, status=status.HTTP_400_BAD_REQUEST)
            dependencies = _user_dependencies(user)
            if any(dependencies.values()):
                return Response(
                    {"detail": "User cannot be deleted because related data exists.", "dependencies": dependencies},
                    status=status.HTTP_409_CONFLICT,
                )
            user.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class UserStatusView(AdminAPIView):
    def patch(self, request, user_id):
        serializer = UserStatusUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            user = get_object_or_404(User.objects.select_for_update(), pk=user_id)
            new_status = serializer.validated_data["is_active"]
            if user == request.user and not new_status:
                return Response({"detail": "You cannot disable your own account."}, status=status.HTTP_400_BAD_REQUEST)
            if user.is_staff and user.is_active and not new_status and _active_staff_count() <= 1:
                return Response({"detail": "The last active staff administrator cannot be disabled."}, status=status.HTTP_400_BAD_REQUEST)
            user.is_active = new_status
            user.save(update_fields=["is_active"])
        return Response(AdminUserSerializer(get_object_or_404(user_queryset(), pk=user_id)).data)


def _active_staff_count():
    return User.objects.select_for_update().filter(is_staff=True, is_active=True).count()


def _user_dependencies(user):
    return {
        "crops": user.crops.count(),
        "buyer_inquiries": user.buyer_inquiries.count(),
        "farmer_inquiries": user.farmer_inquiries.count(),
        "conversations": Conversation.objects.filter(Q(buyer=user) | Q(farmer=user)).distinct().count(),
        "messages": user.sent_messages.count(),
        "notifications": user.notifications.count(),
    }


class CropListView(AdminAPIView):
    def get(self, request):
        queryset = crop_queryset()
        params = request.query_params
        search = params.get("search")
        if search:
            queryset = queryset.filter(
                Q(name__icontains=search) | Q(category__icontains=search)
                | Q(description__icontains=search) | Q(farm_location__icontains=search)
                | Q(farmer__username__icontains=search) | Q(farmer__email__icontains=search)
            )
        crop_status = parse_choice(params.get("status"), "status", dict(Crop.STATUS_CHOICES))
        category = parse_choice(params.get("category"), "category", dict(Crop.CATEGORY_CHOICES))
        if crop_status:
            queryset = queryset.filter(status=crop_status)
        if category:
            queryset = queryset.filter(category=category)
        farmer = parse_integer_id(params.get("farmer"), "farmer")
        if farmer:
            queryset = queryset.filter(farmer_id=farmer)
        if params.get("farm_location"):
            queryset = queryset.filter(farm_location__icontains=params["farm_location"])
        for field in ("is_organic", "is_delivery_available", "is_premium_grade"):
            value = parse_boolean(params.get(field), field)
            if value is not None:
                queryset = queryset.filter(**{field: value})
        date_from, date_to = date_range(params)
        if date_from:
            queryset = queryset.filter(created_at__date__gte=date_from)
        if date_to:
            queryset = queryset.filter(created_at__date__lte=date_to)
        ordering = parse_ordering(
            params.get("ordering"), {"created_at", "updated_at", "price_per_unit", "quantity", "name"}, "-created_at"
        )
        return paginate(request, queryset.order_by(ordering, "id"), AdminCropSerializer)


class CropDetailView(AdminAPIView):
    def get(self, request, crop_id):
        crop = get_object_or_404(crop_queryset(), pk=crop_id)
        return Response(AdminCropSerializer(crop, context={"request": request}).data)

    def delete(self, request, crop_id):
        with transaction.atomic():
            crop = get_object_or_404(Crop.objects.select_for_update(), pk=crop_id)
            dependencies = {
                "inquiries": crop.inquiries.count(),
                "conversations": Conversation.objects.filter(inquiry__crop=crop).count(),
                "messages": CountMessages.for_crop(crop),
            }
            if dependencies["inquiries"]:
                return Response(
                    {"detail": "Crop cannot be deleted because inquiry history exists.", "dependencies": dependencies},
                    status=status.HTTP_409_CONFLICT,
                )
            crop.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class CountMessages:
    @staticmethod
    def for_crop(crop):
        from chat.models import Message
        return Message.objects.filter(conversation__inquiry__crop=crop).count()


class CropStatusView(AdminAPIView):
    def patch(self, request, crop_id):
        serializer = CropStatusUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            crop = get_object_or_404(Crop.objects.select_for_update(), pk=crop_id)
            if serializer.validated_data['status'] == 'active' and crop.quantity <= 0:
                return Response({'status': ['Active crops must have positive stock.']}, status=status.HTTP_400_BAD_REQUEST)
            if serializer.validated_data['status'] == 'sold_out' and crop.quantity != 0:
                return Response({'status': ['Sold-out crops must have zero stock.']}, status=status.HTTP_400_BAD_REQUEST)
            crop.status = serializer.validated_data["status"]
            crop.save(update_fields=["status", "updated_at"])
        return Response(AdminCropSerializer(get_object_or_404(crop_queryset(), pk=crop_id), context={"request": request}).data)


class InquiryListView(AdminAPIView):
    def get(self, request):
        queryset = inquiry_queryset()
        params = request.query_params
        search = params.get("search")
        if search:
            queryset = queryset.filter(
                Q(crop__name__icontains=search) | Q(buyer__username__icontains=search)
                | Q(buyer__email__icontains=search) | Q(farmer__username__icontains=search)
                | Q(farmer__email__icontains=search) | Q(message__icontains=search)
            )
        inquiry_status = parse_choice(params.get("status"), "status", dict(Inquiry.STATUS_CHOICES))
        if inquiry_status:
            queryset = queryset.filter(status=inquiry_status)
        for field in ("crop", "buyer", "farmer"):
            value = parse_integer_id(params.get(field), field)
            if value:
                queryset = queryset.filter(**{f"{field}_id": value})
        has_conversation = parse_boolean(params.get("has_conversation"), "has_conversation")
        if has_conversation is not None:
            queryset = queryset.filter(conversation__isnull=not has_conversation)
        date_from, date_to = date_range(params)
        if date_from:
            queryset = queryset.filter(created_at__date__gte=date_from)
        if date_to:
            queryset = queryset.filter(created_at__date__lte=date_to)
        ordering = parse_ordering(
            params.get("ordering"), {"created_at", "updated_at", "offered_price", "quantity_requested"}, "-created_at"
        )
        return paginate(request, queryset.order_by(ordering, "id"), AdminInquirySerializer)


class InquiryDetailView(AdminAPIView):
    def get(self, request, inquiry_id):
        inquiry = get_object_or_404(inquiry_queryset(), pk=inquiry_id)
        return Response(AdminInquirySerializer(inquiry).data)


class AdminOrderListView(AdminAPIView):
    def get(self, request):
        queryset = Order.objects.select_related(
            "inquiry",
            "crop",
            "buyer",
            "farmer",
            "cancelled_by",
        ).prefetch_related(
            "history__changed_by",
        ).order_by("-created_at", "id")

        return paginate(
            request,
            queryset,
            OrderSerializer,
        )


class SupportTicketListView(AdminAPIView):
    def get(self, request):
        queryset = support_ticket_queryset()
        params = request.query_params

        search = params.get("search")
        if search:
            queryset = queryset.filter(
                Q(message__icontains=search)
                | Q(user__username__icontains=search)
                | Q(user__email__icontains=search)
                | Q(user__first_name__icontains=search)
                | Q(user__last_name__icontains=search)
            )

        ticket_status = parse_choice(
            params.get("status"),
            "status",
            {
                SupportTicket.Status.PENDING,
                SupportTicket.Status.IN_PROGRESS,
                SupportTicket.Status.RESOLVED,
            },
        )

        if ticket_status:
            queryset = queryset.filter(status=ticket_status)

        ordering = parse_ordering(
            params.get("ordering"),
            {"created_at", "updated_at", "resolved_at"},
            "-created_at",
        )

        return paginate(
            request,
            queryset.order_by(ordering, "id"),
            SupportTicketSerializer,
        )


class SupportTicketDetailView(AdminAPIView):
    def get(self, request, ticket_id):
        ticket = get_object_or_404(
            support_ticket_queryset(),
            pk=ticket_id,
        )

        return Response(
            SupportTicketSerializer(
                ticket,
                context={"request": request},
            ).data
        )

    def patch(self, request, ticket_id):
        new_status = request.data.get("status")

        allowed_statuses = {
            SupportTicket.Status.PENDING,
            SupportTicket.Status.IN_PROGRESS,
            SupportTicket.Status.RESOLVED,
        }

        if new_status not in allowed_statuses:
            return Response(
                {
                    "detail": (
                        "Invalid status. Allowed values are: "
                        "pending, in_progress, resolved."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            ticket = get_object_or_404(
                SupportTicket.objects.select_for_update(),
                pk=ticket_id,
            )

            ticket.status = new_status

            if new_status == SupportTicket.Status.RESOLVED:
                from django.utils import timezone

                if ticket.resolved_at is None:
                    ticket.resolved_at = timezone.now()
            else:
                ticket.resolved_at = None

            ticket.save(
                update_fields=[
                    "status",
                    "resolved_at",
                    "updated_at",
                ]
            )

        ticket = get_object_or_404(
            support_ticket_queryset(),
            pk=ticket_id,
        )

        return Response(
            SupportTicketSerializer(
                ticket,
                context={"request": request},
            ).data
        )


def _distribution(model, field, choices, label_key="label"):
    counts = {row[field]: row["value"] for row in model.objects.values(field).annotate(value=Count("id"))}
    return [{label_key: label, "value": counts.get(value, 0)} for value, label in choices]


def _monthly_trend(queryset, date_field):
    rows = queryset.annotate(month_value=TruncMonth(date_field)).values("month_value").annotate(value=Count("id")).order_by("month_value")
    return [{"month": row["month_value"].strftime("%Y-%m"), "value": row["value"]} for row in rows]


class AnalyticsView(AdminAPIView):
    def get(self, request):
        role_choices = (("farmer", "Farmer"), ("buyer", "Buyer"), ("admin", "Admin"))
        top_crops = Crop.objects.values("name").annotate(count=Count("id")).order_by("-count", "name")[:10]
        active_farmers = User.objects.filter(profile__role="farmer").annotate(
            crop_listing_count=Count("crops", distinct=True),
            farmer_inquiry_count=Count("farmer_inquiries", distinct=True),
        ).annotate(activity_count=Count("crops", distinct=True) + Count("farmer_inquiries", distinct=True)).order_by("-activity_count", "username")[:10]
        active_buyers = User.objects.filter(profile__role="buyer").annotate(
            buyer_inquiry_count=Count("buyer_inquiries", distinct=True)
        ).order_by("-buyer_inquiry_count", "username")[:10]
        return Response({
            "user_role_distribution": _distribution(User, "profile__role", role_choices),
            "user_registration_monthly_trend": _monthly_trend(User.objects.all(), "date_joined"),
            "crop_status_distribution": _distribution(Crop, "status", Crop.STATUS_CHOICES),
            "crop_category_distribution": _distribution(Crop, "category", Crop.CATEGORY_CHOICES),
            "inquiry_status_distribution": _distribution(Inquiry, "status", Inquiry.STATUS_CHOICES),
            "inquiry_monthly_trend": _monthly_trend(Inquiry.objects.all(), "created_at"),
            "top_listed_crop_names": list(top_crops),
            "most_active_farmers": [
                {"id": user.id, "username": user.username, "crop_listing_count": user.crop_listing_count,
                 "farmer_inquiry_count": user.farmer_inquiry_count,
                 "activity_count": user.crop_listing_count + user.farmer_inquiry_count}
                for user in active_farmers
            ],
            "most_active_buyers": [
                {"id": user.id, "username": user.username, "buyer_inquiry_count": user.buyer_inquiry_count}
                for user in active_buyers
            ],
        })


class SummaryReportView(AdminAPIView):
    def get(self, request):
        date_from, date_to = date_range(request.query_params)
        users = User.objects.all()
        crops = Crop.objects.all()
        inquiries = Inquiry.objects.all()
        if date_from:
            users = users.filter(date_joined__date__gte=date_from)
            crops = crops.filter(created_at__date__gte=date_from)
            inquiries = inquiries.filter(created_at__date__gte=date_from)
        if date_to:
            users = users.filter(date_joined__date__lte=date_to)
            crops = crops.filter(created_at__date__lte=date_to)
            inquiries = inquiries.filter(created_at__date__lte=date_to)
        role_counts = {row["profile__role"]: row["count"] for row in users.values("profile__role").annotate(count=Count("id"))}
        crop_statuses = {row["status"]: row["count"] for row in crops.values("status").annotate(count=Count("id"))}
        crop_categories = {row["category"]: row["count"] for row in crops.values("category").annotate(count=Count("id"))}
        inquiry_statuses = {row["status"]: row["count"] for row in inquiries.values("status").annotate(count=Count("id"))}
        total_inquiries = inquiries.count()
        averages = inquiries.aggregate(
            average_offered_price=Avg("offered_price"),
            average_requested_quantity=Avg("quantity_requested"),
        )
        return Response({
            "user_registrations": users.count(),
            "registrations_by_role": {key: role_counts.get(key, 0) for key in ("farmer", "buyer", "admin")},
            "crop_listings": crops.count(),
            "crops_by_status": {key: crop_statuses.get(key, 0) for key, _ in Crop.STATUS_CHOICES},
            "crops_by_category": {key: crop_categories.get(key, 0) for key, _ in Crop.CATEGORY_CHOICES},
            "total_inquiries": total_inquiries,
            "inquiries_by_status": {key: inquiry_statuses.get(key, 0) for key, _ in Inquiry.STATUS_CHOICES},
            "accepted_inquiry_rate": round(inquiry_statuses.get("accepted", 0) * 100 / total_inquiries, 2) if total_inquiries else 0,
            "completed_inquiry_rate": round(inquiry_statuses.get("completed", 0) * 100 / total_inquiries, 2) if total_inquiries else 0,
            "average_offered_price": averages["average_offered_price"] or Decimal("0"),
            "average_requested_quantity": averages["average_requested_quantity"] or Decimal("0"),
        })

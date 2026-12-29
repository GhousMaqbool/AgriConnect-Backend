from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import PermissionDenied
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.session_views import session_user_allowed
from admin_api.permissions import IsStaffAdmin
from notifications_app.models import Notification

from .models import Order, Review
from .ratings import with_farmer_ratings
from .review_serializers import ReviewReplySerializer, ReviewSerializer, ReviewVisibilitySerializer


def require_role(user, role):
    if (
        not session_user_allowed(user) or user.is_staff or user.is_superuser
        or getattr(getattr(user, 'profile', None), 'role', None) != role
    ):
        raise PermissionDenied(f'An active, verified {role} account is required.')


class OrderReviewView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, order_id):
        order = get_object_or_404(
            Order.objects.filter(Q(buyer=request.user) | Q(farmer=request.user)), pk=order_id,
        )
        review = get_object_or_404(Review, order=order)
        return Response(ReviewSerializer(review).data)

    def post(self, request, order_id):
        require_role(request.user, 'buyer')
        serializer = ReviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            # Coordinate with order completion/cancellation and other reviews.
            order = get_object_or_404(
                Order.objects.select_for_update().filter(buyer=request.user), pk=order_id,
            )
            if order.status != 'completed':
                return Response({'error': 'Only completed orders can be reviewed.'}, status=400)
            if Review.objects.filter(order=order).exists():
                return Response({'error': 'This order already has a review.'}, status=400)
            try:
                # Savepoint keeps the outer transaction usable after a unique violation.
                with transaction.atomic():
                    review = serializer.save(order=order, buyer=order.buyer, farmer=order.farmer)
            except IntegrityError:
                if Review.objects.filter(order=order).exists():
                    return Response({'error': 'This order already has a review.'}, status=400)
                raise
            Notification.objects.create(
                user_id=order.farmer_id, notification_type='system', related_id=order.id,
                title='New Order Review',
                message=f'Order #{order.id} received a {review.rating}/5 review.',
            )
            data = serializer.data
        return Response(data, status=201)


class ReviewEditView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, review_id):
        require_role(request.user, 'buyer')
        with transaction.atomic():
            review = get_object_or_404(
                Review.objects.select_for_update().filter(buyer=request.user), pk=review_id,
            )
            serializer = ReviewSerializer(review, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save()
            return Response(serializer.data)


class ReviewReplyView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, review_id):
        require_role(request.user, 'farmer')
        serializer = ReviewReplySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            review = get_object_or_404(
                Review.objects.select_for_update().filter(farmer=request.user), pk=review_id,
            )
            review.farmer_reply = serializer.validated_data['farmer_reply']
            review.save(update_fields=['farmer_reply', 'updated_at'])
            return Response(ReviewSerializer(review).data)


class ReviewPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = 'page_size'
    max_page_size = 100


class FarmerReviewsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, farmer_id):
        farmer = get_object_or_404(
            with_farmer_ratings(User.objects.filter(profile__role='farmer'), 'pk'), pk=farmer_id,
        )
        reviews = Review.objects.filter(farmer=farmer, is_hidden=False)
        paginator = ReviewPagination()
        page = paginator.paginate_queryset(reviews, request)
        response = paginator.get_paginated_response(ReviewSerializer(page, many=True).data)
        response.data.update(avg_rating=farmer.avg_rating, rating_count=farmer.rating_count)
        return response


class ReviewHideView(APIView):
    permission_classes = [IsAuthenticated, IsStaffAdmin]

    def patch(self, request, review_id):
        serializer = ReviewVisibilitySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            review = get_object_or_404(Review.objects.select_for_update(), pk=review_id)
            review.is_hidden = serializer.validated_data['is_hidden']
            review.save(update_fields=['is_hidden', 'updated_at'])
            return Response(ReviewSerializer(review).data)

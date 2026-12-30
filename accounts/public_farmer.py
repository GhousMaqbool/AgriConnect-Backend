"""Read-only public farmer data. Never reuse the private profile serializer."""
from django.contrib.auth.models import User
from django.db.models import Count, IntegerField, OuterRef, Subquery, Value
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from crops.marketplace import MarketplacePagination, MarketplaceParamsSerializer, marketplace_queryset
from crops.models import Crop
from crops.serializers import CropSerializer
from inquiries.models import Order
from inquiries.ratings import with_farmer_ratings

from .public_locations import public_city


def public_farmers():
    # Admin/staff accounts are not public farmers even if their profile is stale.
    return User.objects.filter(
        is_active=True, is_staff=False, is_superuser=False, profile__role='farmer',
    )


def farmer_count(queryset):
    totals = queryset.filter(farmer_id=OuterRef('pk')).order_by().values('farmer_id').annotate(total=Count('pk'))
    return Coalesce(Subquery(totals.values('total')[:1], output_field=IntegerField()), Value(0))


class FarmerPublicProfileSerializer(serializers.Serializer):
    # An explicit allowlist independent of UserProfileSerializer's private fields.
    id = serializers.IntegerField(read_only=True)
    display_name = serializers.SerializerMethodField()
    profile_photo_url = serializers.ImageField(source='profile.profile_image', read_only=True)
    location = serializers.SerializerMethodField()
    member_since = serializers.DateTimeField(source='date_joined', read_only=True)
    avg_rating = serializers.FloatField(read_only=True, allow_null=True)
    rating_count = serializers.IntegerField(read_only=True)
    active_listings_count = serializers.IntegerField(read_only=True)
    completed_orders_count = serializers.IntegerField(read_only=True)

    def get_display_name(self, user):
        # Legacy usernames can be emails or other private login identifiers.
        return user.get_full_name().strip() or 'Farmer'

    def get_location(self, user):
        return public_city(user.profile.address)


class FarmerPublicProfileView(APIView):
    permission_classes = [IsAuthenticated]
    http_method_names = ['get', 'head', 'options']

    def get(self, request, farmer_id):
        farmers = with_farmer_ratings(public_farmers().select_related('profile'), 'pk').annotate(
            active_listings_count=farmer_count(Crop.objects.filter(status='active', quantity__gt=0)),
            completed_orders_count=farmer_count(Order.objects.filter(status='completed')),
        )
        farmer = get_object_or_404(farmers, pk=farmer_id)
        return Response(FarmerPublicProfileSerializer(farmer, context={'request': request}).data)


class FarmerPublicCropsView(APIView):
    permission_classes = [IsAuthenticated]
    http_method_names = ['get', 'head', 'options']

    def get(self, request, farmer_id):
        farmer = get_object_or_404(public_farmers().only('id'), pk=farmer_id)
        # This endpoint exposes pagination only, not a second filter contract.
        params = MarketplaceParamsSerializer(data={
            key: request.query_params[key] for key in ('page', 'page_size')
            if key in request.query_params
        })
        params.is_valid(raise_exception=True)
        crops = marketplace_queryset(params.validated_data).filter(farmer_id=farmer.pk)
        paginator = MarketplacePagination(params.validated_data)
        page = paginator.paginate_queryset(crops, request)
        return paginator.get_paginated_response(CropSerializer(page, many=True, context={'request': request}).data)

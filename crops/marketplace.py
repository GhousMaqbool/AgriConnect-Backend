import math

from django.db.models import F, Q
from rest_framework import serializers
from rest_framework.pagination import PageNumberPagination

from inquiries.ratings import with_farmer_ratings

from .models import Crop


ORDERING = {
    'price': ('price_per_unit', 'id'),
    '-price': ('-price_per_unit', '-id'),
    '-created_at': ('-created_at', '-id'),
    '-rating': (F('avg_rating').desc(nulls_last=True), '-id'),
    '-harvest_date': (F('estimated_harvest_date').desc(nulls_last=True), '-id'),
}


class MarketplaceParamsSerializer(serializers.Serializer):
    search = serializers.CharField(required=False, allow_blank=True, max_length=255)
    category = serializers.CharField(required=False, allow_blank=True, max_length=30)
    city = serializers.CharField(required=False, allow_blank=True, max_length=100)
    min_price = serializers.DecimalField(required=False, max_digits=10, decimal_places=2, min_value=0)
    max_price = serializers.DecimalField(required=False, max_digits=10, decimal_places=2, min_value=0)
    harvest_from = serializers.DateField(required=False, input_formats=['iso-8601'])
    harvest_to = serializers.DateField(required=False, input_formats=['iso-8601'])
    min_rating = serializers.FloatField(required=False, min_value=1, max_value=5)
    in_stock = serializers.CharField(required=False)
    ordering = serializers.ChoiceField(
        choices=list(ORDERING), default='-created_at',
        error_messages={'invalid_choice': 'Must be one of: price, -price, -created_at, -rating, -harvest_date.'},
    )
    page = serializers.IntegerField(min_value=1, default=1)
    page_size = serializers.IntegerField(min_value=1, default=20)

    def validate_min_rating(self, value):
        if not math.isfinite(value):
            raise serializers.ValidationError('Must be a finite number between 1 and 5.')
        return value

    def validate_in_stock(self, value):
        value = value.lower()
        if value not in {'true', 'false', '1', '0'}:
            raise serializers.ValidationError('Must be one of: true, false, 1, 0.')
        return value in {'true', '1'}

    def validate_page_size(self, value):
        return min(value, 50)

    def validate(self, attrs):
        if 'min_price' in attrs and 'max_price' in attrs and attrs['min_price'] > attrs['max_price']:
            raise serializers.ValidationError({'max_price': 'Must be greater than or equal to min_price.'})
        if 'harvest_from' in attrs and 'harvest_to' in attrs and attrs['harvest_from'] > attrs['harvest_to']:
            raise serializers.ValidationError({'harvest_to': 'Must be on or after harvest_from.'})
        return attrs


class MarketplacePagination(PageNumberPagination):
    def __init__(self, params):
        self.params = params

    def get_page_number(self, request, paginator):
        return self.params['page']

    def get_page_size(self, request):
        return self.params['page_size']


def marketplace_queryset(params):
    crops = with_farmer_ratings(
        Crop.objects.select_related('farmer').prefetch_related('images').filter(status='active', quantity__gt=0), 'farmer_id',
    )
    if params.get('search'):
        search = params['search']
        crops = crops.filter(
            Q(name__icontains=search) | Q(description__icontains=search)
            | Q(farmer__first_name__icontains=search) | Q(farmer__last_name__icontains=search)
            | Q(farmer__username__icontains=search)
        )
    for param, lookup in (
        ('category', 'category__iexact'), ('city', 'farm_location__icontains'),
        ('min_price', 'price_per_unit__gte'), ('max_price', 'price_per_unit__lte'),
        ('harvest_from', 'estimated_harvest_date__gte'), ('harvest_to', 'estimated_harvest_date__lte'),
        ('min_rating', 'avg_rating__gte'),
    ):
        if param in params and params[param] != '':
            crops = crops.filter(**{lookup: params[param]})
    if params.get('in_stock') is False:
        # Out-of-stock crops must never bypass the marketplace visibility rules.
        crops = crops.none()
    return crops.order_by(*ORDERING[params['ordering']])

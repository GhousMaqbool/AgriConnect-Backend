from django.db import transaction
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404
from rest_framework import generics, serializers, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.session_views import session_user_allowed
from inquiries.ratings import with_farmer_ratings

from .models import Crop, FavouriteCrop
from .serializers import CropSerializer


class IsVerifiedBuyer(BasePermission):
    message = 'An active, verified buyer account is required.'

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user and user.is_authenticated and session_user_allowed(user)
            and not user.is_staff and not user.is_superuser
            and user.profile.role == 'buyer'
        )


class FavouriteCropSerializer(serializers.ModelSerializer):
    crop = CropSerializer(read_only=True)

    class Meta:
        model = FavouriteCrop
        fields = ['id', 'crop', 'created_at']
        read_only_fields = fields


class AddFavouriteSerializer(serializers.Serializer):
    crop_id = serializers.IntegerField(min_value=1)

    def to_internal_value(self, data):
        if isinstance(data, dict) and set(data) - {'crop_id'}:
            raise serializers.ValidationError({'detail': 'Only crop_id may be supplied.'})
        return super().to_internal_value(data)


class FavouritePagination(PageNumberPagination):
    page_size = 50


class FavouriteCropListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, IsVerifiedBuyer]
    serializer_class = FavouriteCropSerializer
    pagination_class = FavouritePagination

    def get_queryset(self):
        # Keep saved sold-out crops visible, but never expose draft listings.
        return FavouriteCrop.objects.filter(
            buyer=self.request.user, crop__status__in=['active', 'sold_out'],
        ).prefetch_related(Prefetch(
            'crop', queryset=with_farmer_ratings(Crop.objects.select_related('farmer').prefetch_related('images'), 'farmer_id'),
        ))

    def post(self, request, *args, **kwargs):
        serializer = AddFavouriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            # Coordinate with crop updates/deletion and simultaneous favourites.
            crop = get_object_or_404(
                with_farmer_ratings(Crop.objects.select_related('farmer'), 'farmer_id').select_for_update(of=('self',)),
                pk=serializer.validated_data['crop_id'], status='active',
            )
            favourite, created = FavouriteCrop.objects.get_or_create(
                buyer=request.user, crop=crop,
            )
            favourite.crop = crop
            data = self.get_serializer(favourite).data
        return Response(data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


class FavouriteCropDeleteView(APIView):
    permission_classes = [IsAuthenticated, IsVerifiedBuyer]

    def delete(self, request, crop_id):
        with transaction.atomic():
            # Use the same crop lock as add/delete; missing bookmarks are a no-op.
            Crop.objects.select_for_update().filter(pk=crop_id).first()
            FavouriteCrop.objects.filter(buyer=request.user, crop_id=crop_id).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

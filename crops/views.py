from django.db import transaction
from django.shortcuts import get_object_or_404

from rest_framework import status, viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.parsers import (
    MultiPartParser,
    FormParser,
    JSONParser,
)
from rest_framework.decorators import action

from .models import Crop
from .serializers import CropSerializer, ExtraImagesSerializer
from .images import add_extra_images, image_write
from inquiries.ratings import with_farmer_ratings
from .marketplace import MarketplacePagination, MarketplaceParamsSerializer, marketplace_queryset


class CropViewSet(viewsets.ModelViewSet):
    serializer_class = CropSerializer
    permission_classes = [IsAuthenticated]
    parser_classes = [
        MultiPartParser,
        FormParser,
        JSONParser,
    ]

    def get_queryset(self):
        user = self.request.user

        if (
            hasattr(user, "profile")
            and user.profile.role == "farmer"
        ):
            return with_farmer_ratings(
                Crop.objects.filter(farmer=user).select_related('farmer').prefetch_related('images'), 'farmer_id',
            )

        return Crop.objects.none()

    def create(self, request, *args, **kwargs):
        if (
            not hasattr(request.user, "profile")
            or request.user.profile.role != "farmer"
        ):
            return Response(
                {
                    "error": "Only farmers can add crops",
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        serializer = self.get_serializer(
            data=request.data,
        )

        serializer.is_valid(
            raise_exception=True,
        )

        with image_write() as upload:
            serializer.context['image_upload'] = upload
            serializer.save(farmer=request.user)
            serializer.instance = self.get_queryset().get(pk=serializer.instance.pk)
            data = serializer.data

        return Response(
            {
                "message": "Crop added successfully",
                "data": data,
            },
            status=status.HTTP_201_CREATED,
        )

    def update(self, request, *args, **kwargs):
        if (
            not hasattr(request.user, "profile")
            or request.user.profile.role != "farmer"
        ):
            return Response(
                {
                    "error": "Only farmers can update crops",
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        partial = kwargs.pop(
            "partial",
            False,
        )

        self.get_object()
        with image_write() as upload:
            instance = get_object_or_404(
                self.get_queryset().select_for_update(of=('self',)), pk=kwargs['pk'],
            )
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            serializer.is_valid(raise_exception=True)
            serializer.context['image_upload'] = upload
            serializer.save()
            data = serializer.data

        return Response(
            {
                "message": "Crop updated successfully",
                "data": data,
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=['post'], url_path='images')
    def images(self, request, pk=None):
        with image_write() as upload:
            crop = get_object_or_404(
                self.get_queryset().select_for_update(of=('self',)), pk=pk,
            )
            serializer = ExtraImagesSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            add_extra_images(crop, serializer.validated_data['extra_images'], upload)
            data = self.get_serializer(crop).data
        return Response({'message': 'Photos added successfully', 'data': data}, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['delete'], url_path=r'images/(?P<image_id>[0-9]+)')
    def delete_image(self, request, pk=None, image_id=None):
        with transaction.atomic():
            crop = get_object_or_404(
                self.get_queryset().select_for_update(of=('self',)), pk=pk,
            )
            photo = get_object_or_404(crop.images, pk=image_id)
            photo.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    def destroy(self, request, *args, **kwargs):
        if (
            not hasattr(request.user, "profile")
            or request.user.profile.role != "farmer"
        ):
            return Response(
                {
                    "error": "Only farmers can delete crops",
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        with transaction.atomic():
            # Lock the crop while checking its history so an inquiry or order
            # cannot be added between the check and deletion.
            crop = get_object_or_404(
                self.get_queryset().select_for_update(of=('self',)),
                pk=kwargs["pk"],
            )

            if crop.inquiries.exists() or crop.orders.exists():
                return Response(
                    {
                        "error": (
                            "Crop cannot be deleted because inquiry or "
                            "order history exists."
                        ),
                    },
                    status=status.HTTP_409_CONFLICT,
                )

            image = crop.image
            crop.delete()

            if image:
                transaction.on_commit(
                    lambda: image.delete(save=False),
                )

        return Response(
            {
                "message": "Crop deleted successfully",
            },
            status=status.HTTP_200_OK,
        )

    @action(
        detail=False,
        methods=["get"],
        url_path="marketplace",
    )
    def marketplace(self, request):
        # Preserve explicit blank values for validation instead of HTML-form omission rules.
        params = MarketplaceParamsSerializer(data=request.query_params.dict())
        params.is_valid(raise_exception=True)
        paginator = MarketplacePagination(params.validated_data)
        page = paginator.paginate_queryset(marketplace_queryset(params.validated_data), request, view=self)
        return paginator.get_paginated_response(self.get_serializer(page, many=True).data)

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
from .serializers import CropSerializer
from inquiries.ratings import with_farmer_ratings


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
                Crop.objects.filter(farmer=user).select_related('farmer'), 'farmer_id',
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

        serializer.save(
            farmer=request.user,
        )
        serializer.instance = self.get_queryset().get(pk=serializer.instance.pk)

        return Response(
            {
                "message": "Crop added successfully",
                "data": serializer.data,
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
        with transaction.atomic():
            instance = get_object_or_404(
                self.get_queryset().select_for_update(of=('self',)), pk=kwargs['pk'],
            )
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            serializer.is_valid(raise_exception=True)
            serializer.save()

        return Response(
            {
                "message": "Crop updated successfully",
                "data": serializer.data,
            },
            status=status.HTTP_200_OK,
        )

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
        crops = with_farmer_ratings(Crop.objects.select_related('farmer').filter(
            status="active",
        ).order_by(
            "-created_at",
        ), 'farmer_id')

        serializer = self.get_serializer(
            crops,
            many=True,
        )

        return Response(
            {
                "message": (
                    "Marketplace crops fetched successfully"
                ),
                "data": serializer.data,
            },
            status=status.HTTP_200_OK,
        )

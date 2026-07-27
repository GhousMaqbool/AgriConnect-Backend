from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .prediction_serializers import (
    PricePredictionRequestSerializer,
)
from .predictors.price_predictor import (
    PricePredictor,
)


class PricePredictionAPIView(APIView):

    permission_classes = [AllowAny]

    def post(self, request):

        serializer = (
            PricePredictionRequestSerializer(
                data=request.data
            )
        )

        serializer.is_valid(
            raise_exception=True
        )

        predictor = PricePredictor()

        prediction = predictor.predict(
            commodity_code=serializer.validated_data[
                "commodity"
            ],
            mandi_name=serializer.validated_data[
                "mandi"
            ],
            prediction_days=serializer.validated_data[
                "prediction_days"
            ],
        )

        return Response(
            prediction,
            status=status.HTTP_200_OK,
        )

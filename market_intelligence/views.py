from datetime import datetime
from decimal import Decimal

from django.db.models import Max
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Commodity, Mandi, MarketPrice
from .serializers import (
    CommoditySerializer,
    FairPriceAdvisorRequestSerializer,
    MandiSerializer,
    MarketPriceSerializer,
)
from .services.market_analytics_service import (
    MarketAnalyticsError,
    MarketAnalyticsService,
)


class CommodityListAPIView(APIView):
    """
    Return all active commodities supported by AgriConnect.

    Endpoint:
    GET /api/market/commodities/
    """

    permission_classes = [AllowAny]

    def get(self, request):
        commodities = Commodity.objects.filter(
            is_active=True
        ).order_by("name")

        serializer = CommoditySerializer(
            commodities,
            many=True,
        )

        return Response(
            {
                "count": commodities.count(),
                "commodities": serializer.data,
            },
            status=status.HTTP_200_OK,
        )


class MandiListAPIView(APIView):
    """
    Return active mandis.

    Optional query parameter:
    commodity=MAIZE

    Example:
    GET /api/market/mandis/?commodity=MAIZE
    """

    permission_classes = [AllowAny]

    def get(self, request):
        commodity_code = request.query_params.get(
            "commodity"
        )

        mandis = Mandi.objects.filter(
            is_active=True
        )

        if commodity_code:
            mandis = mandis.filter(
                market_prices__commodity__code=(
                    commodity_code.upper()
                )
            )

        mandis = mandis.distinct().order_by("name")

        serializer = MandiSerializer(
            mandis,
            many=True,
        )

        return Response(
            {
                "count": mandis.count(),
                "commodity": (
                    commodity_code.upper()
                    if commodity_code
                    else None
                ),
                "mandis": serializer.data,
            },
            status=status.HTTP_200_OK,
        )


class CurrentMarketPriceAPIView(APIView):
    """
    Return latest/current mandi prices.

    Supported filters:

    commodity=MAIZE
    mandi=Sahiwal
    date=2026-07-10

    Examples:

    GET /api/market/prices/
    GET /api/market/prices/?commodity=MAIZE
    GET /api/market/prices/?commodity=MAIZE&mandi=Sahiwal
    GET /api/market/prices/?date=2026-07-10
    """

    permission_classes = [AllowAny]

    def get(self, request):
        commodity_code = request.query_params.get(
            "commodity"
        )
        mandi_name = request.query_params.get(
            "mandi"
        )
        requested_date = request.query_params.get(
            "date"
        )

        prices = MarketPrice.objects.select_related(
            "commodity",
            "mandi",
        )

        if commodity_code:
            prices = prices.filter(
                commodity__code=commodity_code.upper()
            )

        if mandi_name:
            prices = prices.filter(
                mandi__name__iexact=mandi_name.strip()
            )

        if requested_date:
            parsed_date = self._parse_date(
                requested_date
            )

            if parsed_date is None:
                return Response(
                    {
                        "detail": (
                            "Invalid date format. "
                            "Use YYYY-MM-DD."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            prices = prices.filter(
                price_date=parsed_date
            )

            selected_date = parsed_date

        else:
            selected_date = prices.aggregate(
                latest_date=Max("price_date")
            )["latest_date"]

            if selected_date:
                prices = prices.filter(
                    price_date=selected_date
                )

        prices = prices.order_by(
            "commodity__name",
            "mandi__name",
        )

        serializer = MarketPriceSerializer(
            prices,
            many=True,
        )

        return Response(
            {
                "count": prices.count(),
                "filters": {
                    "commodity": (
                        commodity_code.upper()
                        if commodity_code
                        else None
                    ),
                    "mandi": mandi_name,
                    "date": (
                        selected_date.isoformat()
                        if selected_date
                        else None
                    ),
                },
                "price_unit": {
                    "original": "PKR per 100 KG",
                    "converted": "PKR per 40 KG",
                },
                "prices": serializer.data,
            },
            status=status.HTTP_200_OK,
        )

    @staticmethod
    def _parse_date(value):
        try:
            return datetime.strptime(
                value,
                "%Y-%m-%d",
            ).date()
        except (TypeError, ValueError):
            return None


class MarketPriceDetailAPIView(APIView):
    """
    Return the latest price for one commodity and one mandi.

    Example:
    GET /api/market/latest/?commodity=MAIZE&mandi=Sahiwal
    """

    permission_classes = [AllowAny]

    def get(self, request):
        commodity_code = request.query_params.get(
            "commodity"
        )
        mandi_name = request.query_params.get(
            "mandi"
        )

        if not commodity_code or not mandi_name:
            return Response(
                {
                    "detail": (
                        "Both commodity and mandi query "
                        "parameters are required."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        price = (
            MarketPrice.objects.select_related(
                "commodity",
                "mandi",
            )
            .filter(
                commodity__code=commodity_code.upper(),
                mandi__name__iexact=mandi_name.strip(),
            )
            .order_by("-price_date", "-scraped_at")
            .first()
        )

        if price is None:
            return Response(
                {
                    "detail": (
                        "No market price found for the "
                        "selected commodity and mandi."
                    )
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        previous_price = (
            MarketPrice.objects.filter(
                commodity=price.commodity,
                mandi=price.mandi,
                price_date__lt=price.price_date,
            )
            .order_by("-price_date")
            .first()
        )

        trend = self._calculate_trend(
            current_price=price.average_price,
            previous_price=(
                previous_price.average_price
                if previous_price
                else None
            ),
        )

        serializer = MarketPriceSerializer(price)

        return Response(
            {
                "price": serializer.data,
                "trend": trend,
                "previous_price": (
                    MarketPriceSerializer(
                        previous_price
                    ).data
                    if previous_price
                    else None
                ),
            },
            status=status.HTTP_200_OK,
        )

    @staticmethod
    def _calculate_trend(
        current_price,
        previous_price,
    ):
        if current_price is None or previous_price is None:
            return {
                "direction": "unknown",
                "difference": None,
                "percentage_change": None,
            }

        current = Decimal(current_price)
        previous = Decimal(previous_price)

        difference = current - previous

        if previous == 0:
            percentage_change = None
        else:
            percentage_change = round(
                (difference / previous) * Decimal("100"),
                2,
            )

        if difference > 0:
            direction = "rising"
        elif difference < 0:
            direction = "falling"
        else:
            direction = "stable"

        return {
            "direction": direction,
            "difference": round(difference, 2),
            "percentage_change": percentage_change,
        }


class MarketPriceHistoryAPIView(APIView):
    """
    Return historical price records.

    Filters:

    commodity=MAIZE
    mandi=Sahiwal
    start_date=2026-01-01
    end_date=2026-07-10
    limit=100

    Example:
    GET /api/market/history/?commodity=MAIZE&mandi=Sahiwal
    """

    permission_classes = [AllowAny]

    DEFAULT_LIMIT = 100
    MAX_LIMIT = 1000

    def get(self, request):
        commodity_code = request.query_params.get(
            "commodity"
        )
        mandi_name = request.query_params.get(
            "mandi"
        )
        start_date_value = request.query_params.get(
            "start_date"
        )
        end_date_value = request.query_params.get(
            "end_date"
        )

        limit = self._parse_limit(
            request.query_params.get("limit")
        )

        prices = MarketPrice.objects.select_related(
            "commodity",
            "mandi",
        )

        if commodity_code:
            prices = prices.filter(
                commodity__code=commodity_code.upper()
            )

        if mandi_name:
            prices = prices.filter(
                mandi__name__iexact=mandi_name.strip()
            )

        if start_date_value:
            start_date = self._parse_date(
                start_date_value
            )

            if start_date is None:
                return Response(
                    {
                        "detail": (
                            "Invalid start_date format. "
                            "Use YYYY-MM-DD."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            prices = prices.filter(
                price_date__gte=start_date
            )

        if end_date_value:
            end_date = self._parse_date(
                end_date_value
            )

            if end_date is None:
                return Response(
                    {
                        "detail": (
                            "Invalid end_date format. "
                            "Use YYYY-MM-DD."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            prices = prices.filter(
                price_date__lte=end_date
            )

        prices = prices.order_by(
            "-price_date",
            "commodity__name",
            "mandi__name",
        )

        total_records = prices.count()
        prices = prices[:limit]

        serializer = MarketPriceSerializer(
            prices,
            many=True,
        )

        return Response(
            {
                "total_records": total_records,
                "returned_records": len(
                    serializer.data
                ),
                "limit": limit,
                "filters": {
                    "commodity": (
                        commodity_code.upper()
                        if commodity_code
                        else None
                    ),
                    "mandi": mandi_name,
                    "start_date": start_date_value,
                    "end_date": end_date_value,
                },
                "history": serializer.data,
            },
            status=status.HTTP_200_OK,
        )

    def _parse_limit(self, value):
        if value is None:
            return self.DEFAULT_LIMIT

        try:
            parsed_limit = int(value)
        except (TypeError, ValueError):
            return self.DEFAULT_LIMIT

        if parsed_limit < 1:
            return self.DEFAULT_LIMIT

        return min(
            parsed_limit,
            self.MAX_LIMIT,
        )

    @staticmethod
    def _parse_date(value):
        try:
            return datetime.strptime(
                value,
                "%Y-%m-%d",
            ).date()
        except (TypeError, ValueError):
            return None


class FairPriceAdvisorAPIView(APIView):
    """Return explainable, market-data-based fair-price advice."""

    permission_classes = [AllowAny]

    def post(self, request):
        serializer = FairPriceAdvisorRequestSerializer(
            data=request.data
        )
        serializer.is_valid(raise_exception=True)

        service = MarketAnalyticsService()

        try:
            result = service.advise(
                **serializer.validated_data
            )
        except MarketAnalyticsError as exc:
            return Response(
                {
                    "success": False,
                    "error": {
                        "code": exc.code,
                        "detail": exc.detail,
                    },
                },
                status=exc.status_code,
            )

        return Response(
            result,
            status=status.HTTP_200_OK,
        )

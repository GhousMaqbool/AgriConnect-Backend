from datetime import timedelta
from decimal import Decimal

from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory

from .models import Commodity, Mandi, MarketPrice
from .services.market_analytics_service import (
    MarketAnalyticsError,
    MarketAnalyticsService,
)
from .services.price_unit_converter import (
    UnsupportedPriceUnitError,
    convert_price_unit,
)
from .views import FairPriceAdvisorAPIView


class MarketAnalyticsServiceTests(TestCase):
    """Test the statistical and rule-based advisor behavior."""

    def setUp(self):
        self.commodity = Commodity.objects.create(
            code="MAIZE",
            name="Maize",
            amis_commodity_id=1,
        )
        self.mandi = Mandi.objects.create(
            name="Sahiwal",
            normalized_name="sahiwal",
        )
        self.service = MarketAnalyticsService()
        self.today = timezone.localdate()

    def _create_prices(
        self,
        prices,
        *,
        latest_age_days=0,
        price_unit="PKR_PER_100KG",
    ):
        latest_date = self.today - timedelta(
            days=latest_age_days
        )
        first_date = latest_date - timedelta(
            days=len(prices) - 1
        )

        for offset, price in enumerate(prices):
            average_price = Decimal(str(price))
            MarketPrice.objects.create(
                commodity=self.commodity,
                mandi=self.mandi,
                price_date=first_date + timedelta(days=offset),
                minimum_price=average_price - Decimal("1"),
                maximum_price=average_price + Decimal("1"),
                average_price=average_price,
                price_unit=price_unit,
                source="AMIS",
            )

    def _advise(
        self,
        *,
        asking_price=Decimal("100"),
        asking_price_unit="PKR_PER_100KG",
        quality_grade="B",
        transport_cost=Decimal("0"),
        transport_cost_unit=None,
    ):
        return self.service.advise(
            commodity=self.commodity,
            mandi=self.mandi,
            asking_price=asking_price,
            asking_price_unit=asking_price_unit,
            quality_grade=quality_grade,
            quantity=Decimal("100"),
            transport_cost_per_unit=transport_cost,
            transport_cost_unit=transport_cost_unit,
            as_of_date=self.today,
        )

    def test_increasing_trend(self):
        self._create_prices([100] * 7 + [110] * 7)

        result = self._advise(asking_price=Decimal("110"))

        self.assertEqual(
            result["market_analysis"]["trend"],
            "increasing",
        )

    def test_decreasing_trend(self):
        self._create_prices([110] * 7 + [100] * 7)

        result = self._advise()

        self.assertEqual(
            result["market_analysis"]["trend"],
            "decreasing",
        )

    def test_stable_trend(self):
        self._create_prices([100] * 14)

        result = self._advise()

        self.assertEqual(
            result["market_analysis"]["trend"],
            "stable",
        )

    def test_grade_a_adjustment(self):
        self._create_prices([100] * 30)

        result = self._advise(quality_grade="A")

        self.assertEqual(
            result["advisor"]["recommended_price"],
            Decimal("105.00"),
        )

    def test_grade_c_adjustment(self):
        self._create_prices([100] * 30)

        result = self._advise(quality_grade="C")

        self.assertEqual(
            result["advisor"]["recommended_price"],
            Decimal("95.00"),
        )

    def test_transport_adjustment(self):
        self._create_prices([100] * 30)

        result = self._advise(
            transport_cost=Decimal("10"),
            transport_cost_unit="PKR_PER_100KG",
        )

        self.assertEqual(
            result["advisor"]["recommended_price"],
            Decimal("90.00"),
        )

    def test_transport_cost_conversion(self):
        self._create_prices([100] * 30)

        result = self._advise(
            transport_cost=Decimal("4"),
            transport_cost_unit="PKR_PER_40KG",
        )

        self.assertEqual(
            result["input"][
                "normalised_transport_cost_per_unit"
            ],
            Decimal("10.00"),
        )
        self.assertEqual(
            result["advisor"]["recommended_price"],
            Decimal("90.00"),
        )

    def test_input_response_contains_normalised_asking_price(self):
        self._create_prices([8500] * 30)

        result = self._advise(
            asking_price=Decimal("3400"),
            asking_price_unit="PKR_PER_40KG",
        )

        self.assertEqual(
            result["input"]["normalised_asking_price"],
            Decimal("8500.00"),
        )
        self.assertEqual(
            result["input"]["normalised_unit"],
            "PKR_PER_100KG",
        )

    def test_non_100kg_market_unit_is_supported(self):
        self._create_prices(
            [3400] * 30,
            price_unit="PKR_PER_40KG",
        )

        result = self._advise(
            asking_price=Decimal("8500"),
            asking_price_unit="PKR_PER_100KG",
        )

        self.assertEqual(result["unit"], "PKR_PER_40KG")
        self.assertEqual(
            result["input"]["normalised_asking_price"],
            Decimal("3400.00"),
        )
        self.assertEqual(
            result["advisor"]["assessment"],
            "fair",
        )

    def test_asking_price_below_market(self):
        self._create_prices([100] * 30)

        result = self._advise(
            asking_price=Decimal("94.99")
        )

        self.assertEqual(
            result["advisor"]["assessment"],
            "below_market",
        )

    def test_asking_price_inside_fair_range(self):
        self._create_prices([100] * 30)

        result = self._advise(
            asking_price=Decimal("100")
        )

        self.assertEqual(
            result["advisor"]["assessment"],
            "fair",
        )
        self.assertLessEqual(
            result["advisor"]["fair_minimum"],
            result["advisor"]["asking_price"],
        )
        self.assertGreaterEqual(
            result["advisor"]["fair_maximum"],
            result["advisor"]["asking_price"],
        )

    def test_asking_price_far_above_market(self):
        self._create_prices([100] * 30)

        result = self._advise(
            asking_price=Decimal("110.01")
        )

        self.assertEqual(
            result["advisor"]["assessment"],
            "far_above_market",
        )

    def test_high_confidence(self):
        self._create_prices([100] * 30)

        result = self._advise()

        self.assertEqual(
            result["confidence"]["level"],
            "high",
        )

    def test_medium_confidence(self):
        self._create_prices(
            [100] * 14,
            latest_age_days=4,
        )

        result = self._advise()

        self.assertEqual(
            result["confidence"]["level"],
            "medium",
        )

    def test_low_confidence(self):
        self._create_prices(
            [100] * 14,
            latest_age_days=8,
        )

        result = self._advise()

        self.assertEqual(
            result["confidence"]["level"],
            "low",
        )

    def test_missing_market_records(self):
        with self.assertRaises(MarketAnalyticsError) as context:
            self._advise()

        self.assertEqual(
            context.exception.code,
            "market_records_not_found",
        )


class FairPriceAdvisorAPITests(TestCase):
    """Test request validation and endpoint error handling."""

    def setUp(self):
        self.commodity = Commodity.objects.create(
            code="MAIZE",
            name="Maize",
            amis_commodity_id=1,
        )
        self.mandi = Mandi.objects.create(
            name="Sahiwal",
            normalized_name="sahiwal",
        )
        self.factory = APIRequestFactory()
        self.view = FairPriceAdvisorAPIView.as_view()

    def test_invalid_request_data(self):
        request = self.factory.post(
            "/api/market/fair-price-advisor/",
            {
                "commodity_id": self.commodity.pk,
                "mandi_id": self.mandi.pk,
                "quality_grade": "premium",
                "quantity": 0,
                "transport_cost_per_unit": -1,
            },
            format="json",
        )

        response = self.view(request)

        self.assertEqual(response.status_code, 400)
        self.assertIn("asking_price", response.data)
        self.assertIn("asking_price_unit", response.data)
        self.assertIn("quality_grade", response.data)
        self.assertIn("quantity", response.data)
        self.assertIn(
            "transport_cost_per_unit",
            response.data,
        )

    def test_missing_market_records_response(self):
        request = self.factory.post(
            "/api/market/fair-price-advisor/",
            {
                "commodity_id": self.commodity.pk,
                "mandi_id": self.mandi.pk,
                "asking_price": 100,
                "asking_price_unit": "PKR_PER_100KG",
                "quality_grade": "B",
                "quantity": 100,
            },
            format="json",
        )

        response = self.view(request)

        self.assertEqual(response.status_code, 404)
        self.assertFalse(response.data["success"])
        self.assertEqual(
            response.data["error"]["code"],
            "market_records_not_found",
        )

    def test_unsupported_asking_price_unit(self):
        request = self.factory.post(
            "/api/market/fair-price-advisor/",
            {
                "commodity_id": self.commodity.pk,
                "mandi_id": self.mandi.pk,
                "asking_price": 100,
                "asking_price_unit": "PKR_PER_BAG",
                "quality_grade": "B",
                "quantity": 100,
            },
            format="json",
        )

        response = self.view(request)

        self.assertEqual(response.status_code, 400)
        self.assertIn("asking_price_unit", response.data)

    def test_transport_unit_is_required_with_transport_cost(self):
        request = self.factory.post(
            "/api/market/fair-price-advisor/",
            {
                "commodity_id": self.commodity.pk,
                "mandi_id": self.mandi.pk,
                "asking_price": 100,
                "asking_price_unit": "PKR_PER_100KG",
                "quality_grade": "B",
                "quantity": 100,
                "transport_cost_per_unit": 10,
            },
            format="json",
        )

        response = self.view(request)

        self.assertEqual(response.status_code, 400)
        self.assertIn("transport_cost_unit", response.data)


class PriceUnitConversionTests(SimpleTestCase):
    """Test reusable, Decimal-only price-unit conversion."""

    def test_per_kg_to_per_100kg(self):
        self.assertEqual(
            convert_price_unit(
                Decimal("34"),
                "PKR_PER_KG",
                "PKR_PER_100KG",
            ),
            Decimal("3400.00"),
        )

    def test_per_40kg_to_per_100kg(self):
        self.assertEqual(
            convert_price_unit(
                Decimal("3400"),
                "PKR_PER_40KG",
                "PKR_PER_100KG",
            ),
            Decimal("8500.00"),
        )

    def test_per_50kg_to_per_100kg(self):
        self.assertEqual(
            convert_price_unit(
                Decimal("4250"),
                "PKR_PER_50KG",
                "PKR_PER_100KG",
            ),
            Decimal("8500.00"),
        )

    def test_same_unit_conversion(self):
        self.assertEqual(
            convert_price_unit(
                Decimal("8500"),
                "PKR_PER_100KG",
                "PKR_PER_100KG",
            ),
            Decimal("8500.00"),
        )

    def test_decimal_rounding_uses_half_up(self):
        self.assertEqual(
            convert_price_unit(
                Decimal("1.01"),
                "PKR_PER_40KG",
                "PKR_PER_100KG",
            ),
            Decimal("2.53"),
        )

    def test_unsupported_unit(self):
        with self.assertRaises(UnsupportedPriceUnitError):
            convert_price_unit(
                Decimal("100"),
                "PKR_PER_BAG",
                "PKR_PER_100KG",
            )

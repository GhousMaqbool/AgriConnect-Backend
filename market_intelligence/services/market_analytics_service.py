from datetime import date
from decimal import Decimal
from typing import Optional

from django.db.models import F
from django.utils import timezone

from market_intelligence.models import Commodity, Mandi, MarketPrice
from market_intelligence.services.price_unit_converter import (
    UnsupportedPriceUnitError,
    convert_price_unit,
)


TREND_INCREASING_PERCENT = Decimal("2")
TREND_DECREASING_PERCENT = Decimal("-2")

QUALITY_ADJUSTMENTS = {
    "A": Decimal("5"),
    "B": Decimal("0"),
    "C": Decimal("-5"),
    "damaged": Decimal("-10"),
}

LATEST_PRICE_WEIGHT = Decimal("0.40")
RECENT_AVERAGE_WEIGHT = Decimal("0.40")
THIRTY_RECORD_AVERAGE_WEIGHT = Decimal("0.20")
FAIR_RANGE_PERCENT = Decimal("3")

BELOW_MARKET_PERCENT = Decimal("-5")
FAIR_UPPER_PERCENT = Decimal("5")
SLIGHTLY_ABOVE_UPPER_PERCENT = Decimal("10")

RECENT_WINDOW_SIZE = 7
MAXIMUM_RECORDS = 30
MINIMUM_VALID_RECORDS = 7

HIGH_CONFIDENCE_RECORDS = 25
MEDIUM_CONFIDENCE_RECORDS = 14
HIGH_CONFIDENCE_MAX_AGE_DAYS = 3
MEDIUM_CONFIDENCE_MAX_AGE_DAYS = 7
HIGH_VOLATILITY_PERCENT = Decimal("10")

MONEY_QUANTUM = Decimal("0.01")
PERCENT_QUANTUM = Decimal("0.01")

DISCLAIMER = (
    "This result is a market-data-based recommendation, not a "
    "guaranteed future-price prediction."
)


class MarketAnalyticsError(Exception):
    """A clear, client-safe error raised by the advisor service."""

    def __init__(
        self,
        code: str,
        detail: str,
        status_code: int = 400,
    ) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status_code = status_code


class MarketAnalyticsService:
    """Build an explainable fair-price recommendation from market data."""

    def advise(
        self,
        *,
        commodity: Commodity,
        mandi: Mandi,
        asking_price: Decimal,
        asking_price_unit: str,
        quality_grade: str,
        quantity: Decimal,
        transport_cost_per_unit: Decimal = Decimal("0"),
        transport_cost_unit: Optional[str] = None,
        as_of_date: Optional[date] = None,
    ) -> dict:
        """
        Calculate market statistics, a fair range, and rule-based advice.

        Quantity is accepted and validated by the API but is deliberately
        not used as a price adjustment until a reliable quantity convention
        exists in the market data.
        """

        del quantity

        today = as_of_date or timezone.localdate()
        records = self._load_recent_records(
            commodity=commodity,
            mandi=mandi,
            as_of_date=today,
        )

        if not records:
            raise MarketAnalyticsError(
                code="market_records_not_found",
                detail=(
                    "No valid market price records were found for the "
                    "selected commodity and mandi."
                ),
                status_code=404,
            )

        if len(records) < MINIMUM_VALID_RECORDS:
            raise MarketAnalyticsError(
                code="insufficient_market_records",
                detail=(
                    f"At least {MINIMUM_VALID_RECORDS} valid market "
                    "records are required for fair-price advice."
                ),
            )

        market_unit = records[0]["price_unit"]

        try:
            normalised_asking_price = convert_price_unit(
                asking_price,
                asking_price_unit,
                market_unit,
            )

            if transport_cost_unit is None:
                if transport_cost_per_unit != 0:
                    raise MarketAnalyticsError(
                        code="transport_cost_unit_required",
                        detail=(
                            "transport_cost_unit is required when a "
                            "transport cost is provided."
                        ),
                    )

                normalised_transport_cost = Decimal("0.00")
            else:
                normalised_transport_cost = convert_price_unit(
                    transport_cost_per_unit,
                    transport_cost_unit,
                    market_unit,
                )
        except UnsupportedPriceUnitError as exc:
            raise MarketAnalyticsError(
                code="unsupported_price_unit",
                detail=str(exc),
            ) from exc

        market_analysis = self._calculate_market_analysis(
            records=records,
            as_of_date=today,
        )
        market_analysis["unit"] = market_unit
        advisor = self._calculate_advisor(
            asking_price=normalised_asking_price,
            quality_grade=quality_grade,
            transport_cost_per_unit=normalised_transport_cost,
            market_analysis=market_analysis,
        )
        advisor["unit"] = market_unit
        confidence = self._calculate_confidence(
            market_analysis=market_analysis,
        )

        return {
            "success": True,
            "commodity": {
                "id": commodity.pk,
                "name": commodity.name,
            },
            "mandi": {
                "id": mandi.pk,
                "name": mandi.name,
            },
            "unit": market_unit,
            "input": {
                "asking_price": self._money(asking_price),
                "asking_price_unit": asking_price_unit,
                "normalised_asking_price": (
                    normalised_asking_price
                ),
                "normalised_unit": market_unit,
                "transport_cost_per_unit": self._money(
                    transport_cost_per_unit
                ),
                "transport_cost_unit": transport_cost_unit,
                "normalised_transport_cost_per_unit": (
                    normalised_transport_cost
                ),
                "normalised_transport_cost_unit": market_unit,
            },
            "market_analysis": market_analysis,
            "advisor": advisor,
            "confidence": confidence,
            "disclaimer": DISCLAIMER,
        }

    @staticmethod
    def _load_recent_records(
        *,
        commodity: Commodity,
        mandi: Mandi,
        as_of_date: date,
    ) -> list[dict]:
        """
        Return up to 30 valid, unique-date records in the latest unit.

        A date can have records from multiple sources. The most recently
        scraped valid row is retained, and older records using a different
        unit are not mixed into the calculations.
        """

        queryset = (
            MarketPrice.objects.filter(
                commodity=commodity,
                mandi=mandi,
                price_date__lte=as_of_date,
                minimum_price__gt=0,
                maximum_price__gt=0,
                average_price__gt=0,
                minimum_price__lte=F("average_price"),
                average_price__lte=F("maximum_price"),
            )
            .exclude(price_unit="")
            .values(
                "price_date",
                "minimum_price",
                "maximum_price",
                "average_price",
                "price_unit",
            )
            .order_by(
                "-price_date",
                "-scraped_at",
                "-pk",
            )
        )

        records: list[dict] = []
        seen_dates: set[date] = set()
        selected_unit: Optional[str] = None

        for record in queryset.iterator(chunk_size=100):
            if selected_unit is None:
                selected_unit = record["price_unit"]

            if record["price_unit"] != selected_unit:
                continue

            if record["price_date"] in seen_dates:
                continue

            seen_dates.add(record["price_date"])
            records.append(record)

            if len(records) == MAXIMUM_RECORDS:
                break

        return records

    def _calculate_market_analysis(
        self,
        *,
        records: list[dict],
        as_of_date: date,
    ) -> dict:
        """Calculate descriptive statistics from available records."""

        latest_record = records[0]
        prices = [
            Decimal(record["average_price"])
            for record in records
        ]
        recent_prices = prices[:RECENT_WINDOW_SIZE]
        previous_prices = prices[
            RECENT_WINDOW_SIZE : RECENT_WINDOW_SIZE * 2
        ]

        average_7 = self._mean(recent_prices)
        previous_average_7 = (
            self._mean(previous_prices)
            if len(previous_prices) == RECENT_WINDOW_SIZE
            else None
        )
        average_30 = self._mean(prices)
        change_percentage = self._change_percentage(
            current=average_7,
            previous=previous_average_7,
        )
        trend = self._classify_trend(change_percentage)
        latest_record_age_days = max(
            (as_of_date - latest_record["price_date"]).days,
            0,
        )

        return {
            "latest_price": self._money(
                latest_record["average_price"]
            ),
            "latest_minimum": self._money(
                latest_record["minimum_price"]
            ),
            "latest_maximum": self._money(
                latest_record["maximum_price"]
            ),
            "average_7": self._money(average_7),
            "previous_average_7": (
                self._money(previous_average_7)
                if previous_average_7 is not None
                else None
            ),
            "average_30": self._money(average_30),
            "median_30": self._money(
                self._median(prices)
            ),
            "minimum_30": self._money(min(prices)),
            "maximum_30": self._money(max(prices)),
            "change_percentage": (
                self._percent(change_percentage)
                if change_percentage is not None
                else None
            ),
            "trend": trend,
            "volatility": self._percent(
                self._volatility_percentage(prices)
            ),
            "records_used": len(records),
            "latest_record_date": (
                latest_record["price_date"].isoformat()
            ),
            "latest_record_age_days": latest_record_age_days,
        }

    def _calculate_advisor(
        self,
        *,
        asking_price: Decimal,
        quality_grade: str,
        transport_cost_per_unit: Decimal,
        market_analysis: dict,
    ) -> dict:
        """Calculate the quality-adjusted recommendation and assessment."""

        base_fair_price = (
            market_analysis["latest_price"]
            * LATEST_PRICE_WEIGHT
            + market_analysis["average_7"]
            * RECENT_AVERAGE_WEIGHT
            + market_analysis["average_30"]
            * THIRTY_RECORD_AVERAGE_WEIGHT
        )
        quality_adjustment = QUALITY_ADJUSTMENTS[quality_grade]
        quality_adjusted_price = base_fair_price * (
            Decimal("1")
            + quality_adjustment / Decimal("100")
        )
        recommended_price = (
            quality_adjusted_price
            - transport_cost_per_unit
        )

        if recommended_price <= 0:
            raise MarketAnalyticsError(
                code="invalid_transport_adjustment",
                detail=(
                    "Transport cost per unit must be lower than the "
                    "quality-adjusted fair price."
                ),
            )

        fair_range_fraction = (
            FAIR_RANGE_PERCENT / Decimal("100")
        )
        fair_minimum = recommended_price * (
            Decimal("1") - fair_range_fraction
        )
        fair_maximum = recommended_price * (
            Decimal("1") + fair_range_fraction
        )
        asking_price_difference = (
            (asking_price - recommended_price)
            / recommended_price
            * Decimal("100")
        )
        assessment = self._classify_asking_price(
            asking_price_difference
        )
        is_inside_fair_range = (
            fair_minimum <= asking_price <= fair_maximum
        )
        recommendation = self._build_recommendation(
            assessment=assessment,
            trend=market_analysis["trend"],
            is_inside_fair_range=is_inside_fair_range,
        )

        return {
            "base_fair_price": self._money(base_fair_price),
            "quality_adjustment_percentage": quality_adjustment,
            "transport_adjustment": self._money(
                transport_cost_per_unit
            ),
            "recommended_price": self._money(recommended_price),
            "fair_minimum": self._money(fair_minimum),
            "fair_maximum": self._money(fair_maximum),
            "asking_price": self._money(asking_price),
            "asking_price_difference_percentage": self._percent(
                asking_price_difference
            ),
            "assessment": assessment,
            "recommendation": recommendation,
        }

    @staticmethod
    def _calculate_confidence(
        *,
        market_analysis: dict,
    ) -> dict:
        """Classify confidence from coverage, freshness, and volatility."""

        record_count = market_analysis["records_used"]
        latest_age = market_analysis["latest_record_age_days"]
        volatility = market_analysis["volatility"]
        has_comparison_windows = (
            market_analysis["previous_average_7"] is not None
        )

        if (
            record_count >= HIGH_CONFIDENCE_RECORDS
            and latest_age <= HIGH_CONFIDENCE_MAX_AGE_DAYS
            and volatility <= HIGH_VOLATILITY_PERCENT
            and has_comparison_windows
        ):
            level = "high"
        elif (
            record_count >= MEDIUM_CONFIDENCE_RECORDS
            and latest_age <= MEDIUM_CONFIDENCE_MAX_AGE_DAYS
            and volatility <= HIGH_VOLATILITY_PERCENT
            and has_comparison_windows
        ):
            level = "medium"
        else:
            level = "low"

        reasons = [
            f"{record_count} recent valid records were available",
        ]

        if latest_age <= HIGH_CONFIDENCE_MAX_AGE_DAYS:
            reasons.append(
                "Latest market data is no older than 3 days"
            )
        elif latest_age <= MEDIUM_CONFIDENCE_MAX_AGE_DAYS:
            reasons.append(
                "Latest market data is between 4 and 7 days old"
            )
        else:
            reasons.append(
                f"Latest market data is stale ({latest_age} days old)"
            )

        if volatility <= HIGH_VOLATILITY_PERCENT:
            reasons.append(
                "Price volatility is within the acceptable range"
            )
        else:
            reasons.append(
                "Price volatility is high"
            )

        if has_comparison_windows:
            reasons.append(
                "Both 7-record comparison windows are available"
            )
        else:
            reasons.append(
                "A complete previous 7-record comparison window is "
                "not available"
            )

        return {
            "level": level,
            "reasons": reasons,
        }

    @staticmethod
    def _classify_trend(
        change_percentage: Optional[Decimal],
    ) -> str:
        if change_percentage is None:
            return "stable"

        if change_percentage >= TREND_INCREASING_PERCENT:
            return "increasing"

        if change_percentage <= TREND_DECREASING_PERCENT:
            return "decreasing"

        return "stable"

    @staticmethod
    def _classify_asking_price(
        difference_percentage: Decimal,
    ) -> str:
        if difference_percentage < BELOW_MARKET_PERCENT:
            return "below_market"

        if difference_percentage <= FAIR_UPPER_PERCENT:
            return "fair"

        if difference_percentage <= SLIGHTLY_ABOVE_UPPER_PERCENT:
            return "slightly_above_market"

        return "far_above_market"

    @staticmethod
    def _build_recommendation(
        *,
        assessment: str,
        trend: str,
        is_inside_fair_range: bool,
    ) -> str:
        if assessment == "far_above_market":
            return (
                "Your asking price is significantly above the recent "
                "market range and may reduce buyer interest."
            )

        if assessment == "below_market":
            return (
                "Your asking price is below the calculated fair range. "
                "Consider reviewing it before accepting an offer."
            )

        if trend == "decreasing":
            return (
                "Recent prices are declining. Selling within the "
                "suggested range may reduce further price risk."
            )

        if trend == "increasing" and is_inside_fair_range:
            return (
                "Your asking price is within the fair market range. "
                "The recent trend is increasing, so a short hold may "
                "be considered if the sale is not urgent."
            )

        if assessment == "slightly_above_market":
            return (
                "Your asking price is slightly above the calculated "
                "market level and may take longer to attract buyers."
            )

        return (
            "Your asking price is reasonable based on recent mandi "
            "prices."
        )

    @staticmethod
    def _mean(values: list[Decimal]) -> Decimal:
        return sum(values, Decimal("0")) / Decimal(len(values))

    @staticmethod
    def _median(values: list[Decimal]) -> Decimal:
        ordered_values = sorted(values)
        midpoint = len(ordered_values) // 2

        if len(ordered_values) % 2:
            return ordered_values[midpoint]

        return (
            ordered_values[midpoint - 1]
            + ordered_values[midpoint]
        ) / Decimal("2")

    @classmethod
    def _volatility_percentage(
        cls,
        values: list[Decimal],
    ) -> Decimal:
        mean = cls._mean(values)

        if mean == 0:
            return Decimal("0")

        variance = sum(
            (
                (value - mean) ** 2
                for value in values
            ),
            Decimal("0"),
        ) / Decimal(len(values))

        return (
            variance.sqrt()
            / mean
            * Decimal("100")
        )

    @staticmethod
    def _change_percentage(
        *,
        current: Decimal,
        previous: Optional[Decimal],
    ) -> Optional[Decimal]:
        if previous is None or previous == 0:
            return None

        return (
            (current - previous)
            / previous
            * Decimal("100")
        )

    @staticmethod
    def _money(value: Decimal) -> Decimal:
        return Decimal(value).quantize(MONEY_QUANTUM)

    @staticmethod
    def _percent(value: Decimal) -> Decimal:
        return Decimal(value).quantize(PERCENT_QUANTUM)

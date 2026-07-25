from decimal import Decimal, ROUND_HALF_UP


SUPPORTED_PRICE_UNITS = (
    "PKR_PER_KG",
    "PKR_PER_40KG",
    "PKR_PER_50KG",
    "PKR_PER_100KG",
)

UNIT_QUANTITIES_IN_KG = {
    "PKR_PER_KG": Decimal("1"),
    "PKR_PER_40KG": Decimal("40"),
    "PKR_PER_50KG": Decimal("50"),
    "PKR_PER_100KG": Decimal("100"),
}

MONEY_QUANTUM = Decimal("0.01")


class UnsupportedPriceUnitError(ValueError):
    """Raised when a price-unit conversion is not supported."""


def convert_price_unit(
    amount: Decimal,
    source_unit: str,
    target_unit: str,
) -> Decimal:
    """Convert a Decimal monetary amount between supported weight units."""

    if source_unit not in UNIT_QUANTITIES_IN_KG:
        raise UnsupportedPriceUnitError(
            f"Unsupported source price unit: {source_unit}."
        )

    if target_unit not in UNIT_QUANTITIES_IN_KG:
        raise UnsupportedPriceUnitError(
            f"Unsupported target price unit: {target_unit}."
        )

    if not isinstance(amount, Decimal):
        raise TypeError("Price-unit conversion requires a Decimal amount.")

    if amount < 0:
        raise ValueError("Price-unit conversion amount cannot be negative.")

    source_quantity = UNIT_QUANTITIES_IN_KG[source_unit]
    target_quantity = UNIT_QUANTITIES_IN_KG[target_unit]
    converted_amount = (
        amount
        / source_quantity
        * target_quantity
    )

    return converted_amount.quantize(
        MONEY_QUANTUM,
        rounding=ROUND_HALF_UP,
    )

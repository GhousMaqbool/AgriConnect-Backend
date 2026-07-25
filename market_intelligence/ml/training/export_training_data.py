import argparse
import csv
import os
import sys
from datetime import date
from pathlib import Path


# AgriConnect-Backend project root
BASE_DIR = Path(__file__).resolve().parents[3]

# Project root ko Python import path mein add karo,
# taa ke core.settings import ho sake.
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

os.environ.setdefault(
    "DJANGO_SETTINGS_MODULE",
    "core.settings",
)

import django  # noqa: E402

django.setup()

from django.db.models import F  # noqa: E402

from market_intelligence.models import MarketPrice  # noqa: E402


OUTPUT_FILE = (
    BASE_DIR
    / "market_intelligence"
    / "ml"
    / "data"
    / "processed"
    / "amis_market_prices.csv"
)


def export_market_prices(
    commodity_code: str = "MAIZE",
    source: str = "AMIS",
    output_file: Path = OUTPUT_FILE,
    price_unit: str | None = None,
) -> None:
    commodity_code = commodity_code.strip().upper()
    source = source.strip().upper()
    price_unit = price_unit.strip().upper() if price_unit else None

    output_file.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    prices = (
        MarketPrice.objects.filter(
            commodity__code=commodity_code,
            source=source,
            price_date__lte=date.today(),
            minimum_price__gt=0,
            maximum_price__gt=0,
            average_price__gt=0,
            minimum_price__lte=F("average_price"),
            average_price__lte=F("maximum_price"),
        )
        .select_related(
            "commodity",
            "mandi",
        )
        .order_by(
            "mandi__name",
            "price_date",
        )
    )

    if price_unit:
        prices = prices.filter(price_unit=price_unit)
        selected_unit = price_unit
    else:
        available_units = list(
            prices.order_by()
            .values_list("price_unit", flat=True)
            .distinct()
        )

        if len(available_units) > 1:
            units = ", ".join(sorted(available_units))
            raise RuntimeError(
                "Multiple price units found for this export: "
                f"{units}. Select one with --unit."
            )

        selected_unit = (
            available_units[0]
            if available_units
            else price_unit
        )

    rows = []
    seen_rows = set()
    mandi_names = set()
    exported_dates = []

    for price in prices.iterator():
        row = (
            price.price_date.isoformat(),
            price.commodity.code,
            price.commodity.name,
            price.commodity.local_name,
            price.mandi.name,
            price.mandi.district,
            price.mandi.province,
            price.minimum_price,
            price.maximum_price,
            price.average_price,
            price.arrival_quantity,
            price.price_unit,
            price.source,
            price.source_url,
            (
                price.scraped_at.isoformat()
                if price.scraped_at
                else ""
            ),
        )

        if row in seen_rows:
            continue

        seen_rows.add(row)
        rows.append(row)
        mandi_names.add(price.mandi.name)
        exported_dates.append(price.price_date)

    if not rows:
        raise RuntimeError(
            "No valid market-price rows found for the selected "
            "commodity, source, and unit."
        )

    with output_file.open(
        mode="w",
        encoding="utf-8",
        newline="",
    ) as csv_file:
        writer = csv.writer(csv_file)

        writer.writerow(
            [
                "date",
                "commodity_code",
                "commodity_name",
                "commodity_local_name",
                "mandi",
                "district",
                "province",
                "minimum_price",
                "maximum_price",
                "average_price",
                "arrival_quantity",
                "price_unit",
                "source",
                "source_url",
                "scraped_at",
            ]
        )

        writer.writerows(rows)

    print(f"Exported rows: {len(rows)}")
    print(f"Mandi count: {len(mandi_names)}")
    print(
        f"Date range: {min(exported_dates)} to "
        f"{max(exported_dates)}"
    )
    print(f"Selected commodity: {commodity_code}")
    print(f"Selected source: {source}")
    print(f"Selected unit: {selected_unit}")
    print(f"CSV created at: {output_file}")


def parse_arguments():
    parser = argparse.ArgumentParser(
        description="Export validated AMIS market-price training data."
    )
    parser.add_argument(
        "--commodity",
        default="MAIZE",
        help="Commodity code to export. Default: MAIZE.",
    )
    parser.add_argument(
        "--source",
        default="AMIS",
        help="Market-price source to export. Default: AMIS.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=OUTPUT_FILE,
        help=f"Output CSV path. Default: {OUTPUT_FILE}",
    )
    parser.add_argument(
        "--unit",
        help=(
            "Price unit to export. Required when matching records "
            "contain multiple units."
        ),
    )

    return parser.parse_args()


if __name__ == "__main__":
    arguments = parse_arguments()
    export_market_prices(
        commodity_code=arguments.commodity,
        source=arguments.source,
        output_file=arguments.output,
        price_unit=arguments.unit,
    )

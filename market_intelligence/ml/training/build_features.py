import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd


# ---------------------------------------------------------
# Django project setup
# ---------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[3]

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault(
    "DJANGO_SETTINGS_MODULE",
    "core.settings",
)

import django  # noqa: E402

django.setup()

from market_intelligence.models import MarketPrice  # noqa: E402


# ---------------------------------------------------------
# Configuration
# ---------------------------------------------------------

COMMODITY_CODE = "MAIZE"

MINIMUM_DATES_PER_MANDI = 180

PRIORITY_MANDIS = [
    "Sahiwal",
    "Okara",
    "PakPattan",
    "ArifWala",
    "Chichawatni",
]

INFERENCE_FEATURE_COLUMNS = [
    "mid_price",
    "average_price",
    "lag_1",
    "rolling_min_7",
    "maximum_price",
    "rolling_mean_7",
    "rolling_mean_14",
    "rolling_std_7",
    "short_vs_long_mean",
    "day_of_year",
    "momentum_ratio_30",
    "day",
    "momentum_30",
    "momentum_14",
]

OUTPUT_DIR = (
    PROJECT_ROOT
    / "market_intelligence"
    / "ml"
    / "data"
    / "processed"
)

OUTPUT_FILE = (
    OUTPUT_DIR
    / "maize_training_features.csv"
)

RAW_EXPORT_FILE = (
    OUTPUT_DIR
    / "maize_clean_history.csv"
)


# ---------------------------------------------------------
# Database loading
# ---------------------------------------------------------

def load_market_data() -> pd.DataFrame:
    """
    Load Maize historical AMIS prices from PostgreSQL.
    """

    queryset = (
        MarketPrice.objects.filter(
            commodity__code=COMMODITY_CODE,
            source="AMIS",
            average_price__isnull=False,
        )
        .select_related(
            "commodity",
            "mandi",
        )
        .values(
            "price_date",
            "commodity__code",
            "mandi__name",
            "minimum_price",
            "maximum_price",
            "average_price",
            "arrival_quantity",
        )
        .order_by(
            "mandi__name",
            "price_date",
        )
    )

    data = list(queryset)

    if not data:
        raise RuntimeError(
            f"No historical data found for "
            f"{COMMODITY_CODE}."
        )

    dataframe = pd.DataFrame(data)

    dataframe = dataframe.rename(
        columns={
            "price_date": "date",
            "commodity__code": "commodity_code",
            "mandi__name": "mandi",
        }
    )

    return dataframe


# ---------------------------------------------------------
# Cleaning
# ---------------------------------------------------------

def clean_market_data(
    dataframe: pd.DataFrame,
) -> pd.DataFrame:
    """
    Clean duplicate, missing and invalid market-price records.
    """

    dataframe = dataframe.copy()

    dataframe["date"] = pd.to_datetime(
        dataframe["date"],
        errors="coerce",
    )

    numeric_columns = [
        "minimum_price",
        "maximum_price",
        "average_price",
        "arrival_quantity",
    ]

    for column in numeric_columns:
        dataframe[column] = pd.to_numeric(
            dataframe[column],
            errors="coerce",
        )

    dataframe = dataframe.dropna(
        subset=[
            "date",
            "mandi",
            "average_price",
        ]
    )

    dataframe["mandi"] = (
        dataframe["mandi"]
        .astype(str)
        .str.strip()
    )

    dataframe = dataframe[
        dataframe["mandi"] != ""
    ]

    dataframe = dataframe[
        (dataframe["minimum_price"] > 0)
        & (dataframe["maximum_price"] > 0)
        & (dataframe["average_price"] > 0)
        & (
            dataframe["minimum_price"]
            <= dataframe["average_price"]
        )
        & (
            dataframe["average_price"]
            <= dataframe["maximum_price"]
        )
    ]

    dataframe = dataframe[
        dataframe["arrival_quantity"].isna()
        | (
            dataframe["arrival_quantity"]
            >= 0
        )
    ]

    dataframe = dataframe.drop_duplicates(
        subset=[
            "commodity_code",
            "mandi",
            "date",
        ],
        keep="last",
    )

    dataframe = dataframe.sort_values(
        by=[
            "mandi",
            "date",
        ]
    ).reset_index(drop=True)

    return dataframe


def correct_isolated_price_spikes(
    dataframe: pd.DataFrame,
) -> pd.DataFrame:
    """Correct conservative, isolated extra-zero price records."""

    dataframe = dataframe.copy()
    price_columns = [
        "minimum_price",
        "maximum_price",
        "average_price",
    ]
    correction_mandis = [
        "Sahiwal",
        "Okara",
    ]
    correction_counts = {
        mandi_name: 0
        for mandi_name in correction_mandis
    }

    for mandi_name in correction_mandis:
        mandi_rows = dataframe[
            dataframe["mandi"] == mandi_name
        ].sort_values("date")
        row_indexes = mandi_rows.index.to_list()

        for position in range(1, len(row_indexes) - 1):
            previous_index = row_indexes[position - 1]
            current_index = row_indexes[position]
            next_index = row_indexes[position + 1]

            previous_prices = dataframe.loc[
                previous_index,
                price_columns,
            ].astype(float)
            current_prices = dataframe.loc[
                current_index,
                price_columns,
            ].astype(float)
            next_prices = dataframe.loc[
                next_index,
                price_columns,
            ].astype(float)

            neighboring_medians = pd.concat(
                [previous_prices, next_prices],
                axis=1,
            ).median(axis=1)

            average_ratio = (
                current_prices["average_price"]
                / neighboring_medians["average_price"]
            )
            neighbor_ratios = (
                previous_prices
                / next_prices
            )
            corrected_ratios = (
                (current_prices / 10)
                / neighboring_medians
            )

            is_approximately_tenfold = (
                8 <= average_ratio <= 12
            )
            neighbors_are_consistent = neighbor_ratios.between(
                0.75,
                1.3333333333,
            ).all()
            corrected_prices_are_consistent = corrected_ratios.between(
                0.80,
                1.25,
            ).all()

            if not (
                is_approximately_tenfold
                and neighbors_are_consistent
                and corrected_prices_are_consistent
            ):
                continue

            dataframe.loc[
                current_index,
                price_columns,
            ] = current_prices / 10
            correction_counts[mandi_name] += 1

            correction_date = pd.Timestamp(
                dataframe.at[current_index, "date"]
            ).date().isoformat()
            print(
                f"Corrected isolated price spike: "
                f"{mandi_name} {correction_date}"
            )

    for mandi_name in correction_mandis:
        print(
            f"Isolated spike corrections for {mandi_name}: "
            f"{correction_counts[mandi_name]}"
        )

    return dataframe


# ---------------------------------------------------------
# Mandi filtering
# ---------------------------------------------------------

def select_usable_mandis(
    dataframe: pd.DataFrame,
) -> pd.DataFrame:
    """
    Keep priority mandis with sufficient distinct historical dates.
    """

    sahiwal_cutoff = pd.Timestamp("2023-09-21")
    dataframe = dataframe[
        ~(
            (dataframe["mandi"] == "Sahiwal")
            & (dataframe["date"] < sahiwal_cutoff)
        )
    ].copy()

    print("Sahiwal cutoff applied: 2023-09-21")

    mandi_counts = (
        dataframe.groupby("mandi")["date"]
        .nunique()
        .sort_values(ascending=False)
    )

    print("\nRequested mandis:")

    for mandi_name in PRIORITY_MANDIS:
        print(f"- {mandi_name}")

    usable_mandis = [
        mandi
        for mandi in PRIORITY_MANDIS
        if mandi_counts.get(mandi, 0)
        >= MINIMUM_DATES_PER_MANDI
    ]

    print("\nSelected mandis with real-row counts:")

    if usable_mandis:
        for mandi in usable_mandis:
            print(
                f"- {mandi}: "
                f"{mandi_counts.get(mandi, 0)} real rows"
            )
    else:
        print("- None")

    rejected_mandis = [
        mandi
        for mandi in PRIORITY_MANDIS
        if mandi not in usable_mandis
    ]

    print(
        "\nRequested mandis rejected for "
        "insufficient history:"
    )

    if rejected_mandis:
        for mandi in rejected_mandis:
            print(
                f"- {mandi}: "
                f"{mandi_counts.get(mandi, 0)} real rows"
            )
    else:
        print("- None")

    if not usable_mandis:
        raise RuntimeError(
            "No requested mandi has at least "
            f"{MINIMUM_DATES_PER_MANDI} real historical "
            "observations."
        )

    return dataframe[
        dataframe["mandi"].isin(
            usable_mandis
        )
    ].copy()


# ---------------------------------------------------------
# Daily time-series creation
# ---------------------------------------------------------

def create_daily_series(
    dataframe: pd.DataFrame,
) -> pd.DataFrame:
    """
    Convert each mandi into a daily calendar series.

    Missing calendar dates are inserted.

    Price values are forward-filled only for short gaps of up to
    three days. Arrival quantity is not filled because most
    AMIS records do not provide it.
    """

    daily_frames = []

    for mandi_name, group in dataframe.groupby(
        "mandi"
    ):
        group = (
            group.sort_values("date")
            .set_index("date")
        )

        full_date_range = pd.date_range(
            start=group.index.min(),
            end=group.index.max(),
            freq="D",
        )

        group = group.reindex(
            full_date_range
        )

        group.index.name = "date"

        group["mandi"] = mandi_name
        group["commodity_code"] = (
            COMMODITY_CODE
        )

        group["is_real_observation"] = (
            group["average_price"]
            .notna()
        )

        group["is_interpolated"] = (
            ~group["is_real_observation"]
        ).astype(int)

        price_columns = [
            "minimum_price",
            "maximum_price",
            "average_price",
        ]

        for column in price_columns:
            group[column] = (
                group[column]
                .ffill(
                    limit=3,
                )
            )

        group["has_arrival_data"] = (
            group["arrival_quantity"]
            .notna()
            .astype(int)
        )

        group["arrival_quantity"] = (
            group["arrival_quantity"]
            .fillna(0)
        )

        group = group.reset_index()

        daily_frames.append(group)

    if not daily_frames:
        raise RuntimeError(
            "No daily time-series data could "
            "be created."
        )

    return pd.concat(
        daily_frames,
        ignore_index=True,
    )


# ---------------------------------------------------------
# Feature engineering
# ---------------------------------------------------------

def build_features(
    dataframe: pd.DataFrame,
    include_targets: bool = True,
) -> pd.DataFrame:
    """
    Create historical, trend, volatility, seasonal and calendar
    features without using future information.
    """

    feature_frames = []

    for mandi_name, group in dataframe.groupby(
        "mandi"
    ):
        group = (
            group.sort_values("date")
            .copy()
            .reset_index(drop=True)
        )

        price = group["average_price"]
        shifted_price = price.shift(1)

        minimum_price = group[
            "minimum_price"
        ]

        maximum_price = group[
            "maximum_price"
        ]

        arrival = group[
            "arrival_quantity"
        ]

        # -------------------------------------------------
        # Basic market-price features
        # -------------------------------------------------

        group["price_spread"] = (
            maximum_price
            - minimum_price
        )

        group["relative_price_spread"] = (
            group["price_spread"]
            / price.replace(0, np.nan)
        )

        group["mid_price"] = (
            minimum_price
            + maximum_price
        ) / 2

        # -------------------------------------------------
        # Historical lag features
        # -------------------------------------------------

        group["lag_1"] = price.shift(1)
        group["lag_2"] = price.shift(2)
        group["lag_3"] = price.shift(3)
        group["lag_7"] = price.shift(7)
        group["lag_14"] = price.shift(14)
        group["lag_21"] = price.shift(21)
        group["lag_30"] = price.shift(30)

        # -------------------------------------------------
        # Rolling averages
        # -------------------------------------------------

        group["rolling_mean_3"] = (
            shifted_price.rolling(
                window=3,
                min_periods=3,
            ).mean()
        )

        group["rolling_mean_7"] = (
            shifted_price.rolling(
                window=7,
                min_periods=7,
            ).mean()
        )

        group["rolling_mean_14"] = (
            shifted_price.rolling(
                window=14,
                min_periods=14,
            ).mean()
        )

        group["rolling_mean_21"] = (
            shifted_price.rolling(
                window=21,
                min_periods=21,
            ).mean()
        )

        group["rolling_mean_30"] = (
            shifted_price.rolling(
                window=30,
                min_periods=30,
            ).mean()
        )

        # -------------------------------------------------
        # Rolling volatility
        # -------------------------------------------------

        group["rolling_std_7"] = (
            shifted_price.rolling(
                window=7,
                min_periods=7,
            ).std()
        )

        group["rolling_std_14"] = (
            shifted_price.rolling(
                window=14,
                min_periods=14,
            ).std()
        )

        group["rolling_std_30"] = (
            shifted_price.rolling(
                window=30,
                min_periods=30,
            ).std()
        )

        # -------------------------------------------------
        # Rolling min and max
        # -------------------------------------------------

        group["rolling_min_7"] = (
            shifted_price.rolling(
                window=7,
                min_periods=7,
            ).min()
        )

        group["rolling_max_7"] = (
            shifted_price.rolling(
                window=7,
                min_periods=7,
            ).max()
        )

        group["rolling_min_30"] = (
            shifted_price.rolling(
                window=30,
                min_periods=30,
            ).min()
        )

        group["rolling_max_30"] = (
            shifted_price.rolling(
                window=30,
                min_periods=30,
            ).max()
        )

        # -------------------------------------------------
        # Price-change features
        # -------------------------------------------------

        group["change_1_day"] = (
            price.pct_change(
                periods=1,
                fill_method=None,
            )
        )

        group["change_3_days"] = (
            price.pct_change(
                periods=3,
                fill_method=None,
            )
        )

        group["change_7_days"] = (
            price.pct_change(
                periods=7,
                fill_method=None,
            )
        )

        group["change_14_days"] = (
            price.pct_change(
                periods=14,
                fill_method=None,
            )
        )

        group["change_30_days"] = (
            price.pct_change(
                periods=30,
                fill_method=None,
            )
        )

        # -------------------------------------------------
        # Momentum features
        # -------------------------------------------------

        group["momentum_7"] = (
            group["lag_1"]
            - group["rolling_mean_7"]
        )

        group["momentum_14"] = (
            group["lag_1"]
            - group["rolling_mean_14"]
        )

        group["momentum_30"] = (
            group["lag_1"]
            - group["rolling_mean_30"]
        )

        group["momentum_ratio_7"] = (
            group["lag_1"]
            / group[
                "rolling_mean_7"
            ].replace(0, np.nan)
        )

        group["momentum_ratio_30"] = (
            group["lag_1"]
            / group[
                "rolling_mean_30"
            ].replace(0, np.nan)
        )

        # -------------------------------------------------
        # Trend difference features
        # -------------------------------------------------

        group["short_vs_long_mean"] = (
            group["rolling_mean_7"]
            - group["rolling_mean_30"]
        )

        group["price_position_30"] = (
            group["lag_1"]
            - group["rolling_min_30"]
        ) / (
            (
                group["rolling_max_30"]
                - group["rolling_min_30"]
            ).replace(0, np.nan)
        )

        # -------------------------------------------------
        # Arrival-quantity features
        # -------------------------------------------------

        group["arrival_lag_1"] = (
            arrival.shift(1)
        )

        group["arrival_lag_7"] = (
            arrival.shift(7)
        )

        group["arrival_mean_7"] = (
            arrival.shift(1)
            .rolling(
                window=7,
                min_periods=7,
            )
            .mean()
        )

        group["arrival_mean_30"] = (
            arrival.shift(1)
            .rolling(
                window=30,
                min_periods=30,
            )
            .mean()
        )

        group["arrival_std_30"] = (
            arrival.shift(1)
            .rolling(
                window=30,
                min_periods=30,
            )
            .std()
        )

        # -------------------------------------------------
        # Calendar features
        # -------------------------------------------------

        group["year"] = (
            group["date"].dt.year
        )

        group["month"] = (
            group["date"].dt.month
        )

        group["day"] = (
            group["date"].dt.day
        )

        group["day_of_week"] = (
            group["date"].dt.dayofweek
        )

        group["day_of_year"] = (
            group["date"].dt.dayofyear
        )

        group["week_of_year"] = (
            group["date"]
            .dt.isocalendar()
            .week
            .astype(int)
        )

        group["quarter"] = (
            group["date"].dt.quarter
        )

        group["is_weekend"] = (
            group["day_of_week"]
            .isin([5, 6])
            .astype(int)
        )

        # -------------------------------------------------
        # Crop-season features
        # -------------------------------------------------

        group["is_rabi"] = (
            group["month"]
            .isin([11, 12, 1, 2, 3, 4])
            .astype(int)
        )

        group["is_kharif"] = (
            group["month"]
            .isin([5, 6, 7, 8, 9, 10])
            .astype(int)
        )

        # Maize harvest-related periods in Punjab.
        group["is_spring_maize_period"] = (
            group["month"]
            .isin([2, 3, 4, 5, 6])
            .astype(int)
        )

        group["is_autumn_maize_period"] = (
            group["month"]
            .isin([7, 8, 9, 10, 11])
            .astype(int)
        )

        # -------------------------------------------------
        # Cyclical date features
        # -------------------------------------------------

        group["month_sin"] = np.sin(
            2
            * np.pi
            * group["month"]
            / 12
        )

        group["month_cos"] = np.cos(
            2
            * np.pi
            * group["month"]
            / 12
        )

        group["day_of_week_sin"] = np.sin(
            2
            * np.pi
            * group["day_of_week"]
            / 7
        )

        group["day_of_week_cos"] = np.cos(
            2
            * np.pi
            * group["day_of_week"]
            / 7
        )

        group["day_of_year_sin"] = np.sin(
            2
            * np.pi
            * group["day_of_year"]
            / 365.25
        )

        group["day_of_year_cos"] = np.cos(
            2
            * np.pi
            * group["day_of_year"]
            / 365.25
        )

        if include_targets:
            # ---------------------------------------------
            # Date-based future targets
            # ---------------------------------------------

            target_lookup = group.set_index(
                "date"
            )["average_price"]

            real_observation_lookup = group.set_index(
                "date"
            )["is_real_observation"]

            target_dates_30d = (
                group["date"]
                + pd.to_timedelta(
                    30,
                    unit="D",
                )
            )

            target_prices_30d = target_dates_30d.map(
                target_lookup
            )

            target_is_real_30d = target_dates_30d.map(
                real_observation_lookup
            ).fillna(False)

            group["target_price_30d"] = (
                target_prices_30d.where(
                    target_is_real_30d
                )
            )

            group["target_change_30d"] = (
                (
                    group["target_price_30d"]
                    - group["average_price"]
                )
                / group["average_price"]
            )

        feature_frames.append(group)

    if not feature_frames:
        raise RuntimeError(
            "No feature rows were created."
        )
    return pd.concat(
        feature_frames,
        ignore_index=True,
    )


def build_latest_inference_feature_row(
    price_history: pd.DataFrame,
) -> pd.Series:
    """
    Build the latest target-free 30-day model feature row for one mandi.
    """

    required_columns = {
        "date",
        "commodity_code",
        "mandi",
        "minimum_price",
        "maximum_price",
        "average_price",
        "arrival_quantity",
    }

    missing_columns = sorted(
        required_columns.difference(
            price_history.columns
        )
    )

    if missing_columns:
        raise ValueError(
            "Inference history is missing columns: "
            + ", ".join(missing_columns)
        )

    clean_history = clean_market_data(
        price_history
    )

    if clean_history.empty:
        raise ValueError(
            "No valid price observations are available for inference."
        )

    mandi_names = clean_history["mandi"].unique()

    if len(mandi_names) != 1:
        raise ValueError(
            "Inference history must contain exactly one mandi."
        )

    daily_history = create_daily_series(
        clean_history
    )
    feature_history = build_features(
        daily_history,
        include_targets=False,
    ).replace(
        [np.inf, -np.inf],
        np.nan,
    )

    valid_rows = feature_history.dropna(
        subset=INFERENCE_FEATURE_COLUMNS
    ).sort_values("date")

    if valid_rows.empty:
        raise ValueError(
            "Insufficient chronological history to build the "
            "required 30-day inference features."
        )

    latest_row = valid_rows.iloc[-1]
    latest_features = latest_row[
        INFERENCE_FEATURE_COLUMNS
    ].copy()
    latest_features.name = latest_row["date"]

    return latest_features



# ---------------------------------------------------------
# Final dataset validation
# ---------------------------------------------------------

def prepare_training_dataset(
    dataframe: pd.DataFrame,
) -> pd.DataFrame:
    """
    Remove rows that cannot be used for model training.
    """

    required_feature_columns = [
        "average_price",
        "minimum_price",
        "maximum_price",
        "price_spread",
        "relative_price_spread",
        "lag_1",
        "lag_2",
        "lag_3",
        "lag_7",
        "lag_14",
        "lag_21",
        "lag_30",
        "rolling_mean_3",
        "rolling_mean_7",
        "rolling_mean_14",
        "rolling_mean_21",
        "rolling_mean_30",
        "rolling_std_7",
        "rolling_std_14",
        "rolling_std_30",
        "rolling_min_7",
        "rolling_max_7",
        "rolling_min_30",
        "rolling_max_30",
        "change_1_day",
        "change_3_days",
        "change_7_days",
        "change_14_days",
        "change_30_days",
        "momentum_7",
        "momentum_14",
        "momentum_30",
        "momentum_ratio_7",
        "momentum_ratio_30",
        "short_vs_long_mean",
        "price_position_30",
    ]

    dataframe = dataframe.replace(
        [np.inf, -np.inf],
        np.nan,
    )

    dataframe = dataframe.dropna(
        subset=required_feature_columns
    )

    # Arrival data is optional. Missing arrival features are set to zero
    # while has_arrival_data tells the model whether real data existed.
    arrival_feature_columns = [
        "arrival_lag_1",
        "arrival_lag_7",
        "arrival_mean_7",
        "arrival_mean_30",
        "arrival_std_30",
    ]

    for column in arrival_feature_columns:
        dataframe[column] = (
            dataframe[column]
            .fillna(0)
        )

    # Remove implausible extreme daily price changes.
    dataframe = dataframe[
        dataframe["change_1_day"].between(
            -0.50,
            0.50,
        )
    ]

    dataframe = dataframe[
        dataframe["change_7_days"].between(
            -0.75,
            0.75,
        )
    ]

    dataframe = dataframe[
        dataframe["change_30_days"].between(
            -0.90,
            1.50,
        )
    ]

    dataframe = dataframe.sort_values(
        by=[
            "date",
            "mandi",
        ]
    ).reset_index(drop=True)

    return dataframe


# ---------------------------------------------------------
# Reporting
# ---------------------------------------------------------

def print_summary(
    feature_data: pd.DataFrame,
    training_data: pd.DataFrame,
) -> None:
    print("\nFeature-building summary")
    print("------------------------")

    print(
        f"Total training rows: "
        f"{len(training_data)}"
    )

    print(
        f"Valid 30-day targets: "
        f"{training_data['target_price_30d'].notna().sum()}"
    )

    print(
        f"Real observations: "
        f"{training_data['is_real_observation'].sum()}"
    )

    print(
        f"Filled observations: "
        f"{training_data['is_interpolated'].sum()}"
    )

    print("\nPer-mandi rows:")

    for mandi_name, mandi_features in (
        feature_data.groupby("mandi")
    ):
        mandi_training = training_data[
            training_data["mandi"] == mandi_name
        ]

        print(f"- {mandi_name}")
        print(
            f"  Real observations: "
            f"{mandi_features['is_real_observation'].sum()}"
        )
        print(
            f"  Valid targets before feature drop: "
            f"{mandi_features['target_price_30d'].notna().sum()}"
        )
        print(
            f"  Final usable training rows: "
            f"{len(mandi_training)}"
        )
# ---------------------------------------------------------
# Main execution
# ---------------------------------------------------------

def main() -> None:
    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    print(
        f"Loading {COMMODITY_CODE} historical "
        "prices from PostgreSQL..."
    )

    dataframe = load_market_data()

    dataframe = clean_market_data(
        dataframe
    )

    dataframe = select_usable_mandis(
        dataframe
    )

    dataframe = correct_isolated_price_spikes(
        dataframe
    )

    dataframe.to_csv(
        RAW_EXPORT_FILE,
        index=False,
        encoding="utf-8",
    )

    daily_dataframe = create_daily_series(
        dataframe
    )

    feature_dataframe = build_features(
        daily_dataframe
    )

    training_dataframe = (
        prepare_training_dataset(
            feature_dataframe
        )
    )

    if training_dataframe.empty:
        raise RuntimeError(
            "Feature engineering completed, but "
            "no usable training rows remained."
        )

    training_dataframe.to_csv(
        OUTPUT_FILE,
        index=False,
        encoding="utf-8",
    )

    print_summary(
        feature_data=feature_dataframe,
        training_data=training_dataframe,
    )

    print("\nFiles created:")

    print(
        f"- Clean history: "
        f"{RAW_EXPORT_FILE}"
    )

    print(
        f"- Training features: "
        f"{OUTPUT_FILE}"
    )


if __name__ == "__main__":
    main()

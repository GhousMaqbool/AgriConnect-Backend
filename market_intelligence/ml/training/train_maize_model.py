import json
import re
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.metrics import (
    mean_absolute_error,
    mean_absolute_percentage_error,
    mean_squared_error,
    r2_score,
)
from xgboost import XGBRegressor


# ---------------------------------------------------------
# Paths
# ---------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[3]

DATA_FILE = (
    PROJECT_ROOT
    / "market_intelligence"
    / "ml"
    / "data"
    / "processed"
    / "maize_training_features.csv"
)

MODEL_DIR = (
    PROJECT_ROOT
    / "market_intelligence"
    / "ml"
    / "models"
    / "maize_30day_by_mandi"
)

METRICS_FILE = (
    MODEL_DIR
    / "maize_30day_model_metrics.json"
)


# ---------------------------------------------------------
# Configuration
# ---------------------------------------------------------

HORIZON_DAYS = 30

TARGET_PRICE_COLUMN = "target_price_30d"

TARGET_CHANGE_COLUMN = "target_change_30d"

ALLOWED_MANDIS = [
    "Sahiwal",
    "Okara",
    "PakPattan",
    "ArifWala",
    "Chichawatni",
]

TEST_RATIO = 0.20

MINIMUM_TOTAL_ROWS = 100

MINIMUM_TRAIN_ROWS = 80

MINIMUM_TEST_ROWS = 20

RANDOM_STATE = 42

USE_REDUCED_FEATURE_SET = True

ACCEPTANCE_MIN_IMPROVEMENT_PERCENT = 5.0


# ---------------------------------------------------------
# Model feature columns
# ---------------------------------------------------------

FEATURE_COLUMNS = [
    "average_price",
    "minimum_price",
    "maximum_price",
    "arrival_quantity",
    "has_arrival_data",
    "is_interpolated",

    "price_spread",
    "relative_price_spread",
    "mid_price",

    "lag_1",
    "lag_2",
    "lag_3",
    "lag_7",
    "lag_14",
    "lag_21",
    "lag_30",
    "lag_45",
    "lag_60",

    "rolling_mean_3",
    "rolling_mean_7",
    "rolling_mean_14",
    "rolling_mean_21",
    "rolling_mean_30",
    "rolling_mean_60",

    "rolling_std_7",
    "rolling_std_14",
    "rolling_std_30",
    "rolling_std_60",

    "rolling_min_7",
    "rolling_max_7",
    "rolling_min_30",
    "rolling_max_30",

    "change_1_day",
    "change_3_days",
    "change_7_days",
    "change_14_days",
    "change_30_days",
    "change_60_days",

    "momentum_7",
    "momentum_14",
    "momentum_30",
    "momentum_60",
    "momentum_ratio_7",
    "momentum_ratio_30",

    "short_vs_long_mean",
    "medium_vs_long_mean",
    "price_position_30",

    "arrival_lag_1",
    "arrival_lag_7",
    "arrival_mean_7",
    "arrival_mean_30",
    "arrival_std_30",

    "year",
    "month",
    "day",
    "day_of_week",
    "day_of_year",
    "week_of_year",
    "quarter",
    "is_weekend",

    "is_rabi",
    "is_kharif",
    "is_spring_maize_period",
    "is_autumn_maize_period",

    "month_sin",
    "month_cos",
    "day_of_week_sin",
    "day_of_week_cos",
    "day_of_year_sin",
    "day_of_year_cos",
]

REDUCED_FEATURE_COLUMNS = [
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

missing_reduced_features = [
    feature
    for feature in REDUCED_FEATURE_COLUMNS
    if feature not in FEATURE_COLUMNS
]

if missing_reduced_features:
    raise RuntimeError(
        "Reduced feature set contains unknown features: "
        + ", ".join(missing_reduced_features)
    )

MODEL_FEATURE_COLUMNS = (
    REDUCED_FEATURE_COLUMNS
    if USE_REDUCED_FEATURE_SET
    else FEATURE_COLUMNS
)


# ---------------------------------------------------------
# Data loading
# ---------------------------------------------------------

def load_training_data() -> pd.DataFrame:
    if not DATA_FILE.exists():
        raise FileNotFoundError(
            f"Training dataset not found: {DATA_FILE}"
        )

    dataframe = pd.read_csv(
        DATA_FILE,
        parse_dates=["date"],
    )

    if dataframe.empty:
        raise RuntimeError(
            "Training dataset is empty."
        )

    required_columns = [
        "date",
        "mandi",
        "average_price",
        TARGET_PRICE_COLUMN,
        TARGET_CHANGE_COLUMN,
        *MODEL_FEATURE_COLUMNS,
    ]

    missing_columns = [
        column
        for column in required_columns
        if column not in dataframe.columns
    ]

    if missing_columns:
        raise RuntimeError(
            "Training dataset is missing columns: "
            + ", ".join(missing_columns)
        )

    numeric_columns = list(
        dict.fromkeys(
            [
                *MODEL_FEATURE_COLUMNS,
                TARGET_PRICE_COLUMN,
                TARGET_CHANGE_COLUMN,
            ]
        )
    )

    for column in numeric_columns:
        dataframe[column] = pd.to_numeric(
            dataframe[column],
            errors="coerce",
        )

    dataframe = dataframe.replace(
        [np.inf, -np.inf],
        np.nan,
    )

    dataframe = dataframe.dropna(
        subset=[
            "date",
            "mandi",
            "average_price",
            TARGET_PRICE_COLUMN,
            TARGET_CHANGE_COLUMN,
            *MODEL_FEATURE_COLUMNS,
        ]
    )

    # Remove unrealistic 30-day target movements.
    dataframe = dataframe[
        dataframe[TARGET_CHANGE_COLUMN].between(
            -0.60,
            1.00,
        )
    ]

    return dataframe.sort_values(
        by=[
            "mandi",
            "date",
        ]
    ).reset_index(drop=True)


# ---------------------------------------------------------
# Model
# ---------------------------------------------------------

def build_model() -> XGBRegressor:
    return XGBRegressor(
        objective="reg:squarederror",
        n_estimators=300,
        learning_rate=0.025,
        max_depth=3,
        min_child_weight=5,
        subsample=0.80,
        colsample_bytree=0.75,
        reg_alpha=0.50,
        reg_lambda=2.00,
        gamma=0.05,
        random_state=RANDOM_STATE,
        n_jobs=-1,
    )


# ---------------------------------------------------------
# Time-based split
# ---------------------------------------------------------

def time_based_split(
    dataframe: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    dataframe = dataframe.sort_values(
        "date"
    ).reset_index(drop=True)

    unique_dates = sorted(
        dataframe["date"]
        .dropna()
        .unique()
    )

    if len(unique_dates) < 60:
        raise RuntimeError(
            "Not enough distinct dates for "
            "time-based model evaluation."
        )

    split_index = int(
        len(unique_dates)
        * (1 - TEST_RATIO)
    )

    split_index = max(
        1,
        min(
            split_index,
            len(unique_dates) - 1,
        ),
    )

    split_date = unique_dates[
        split_index
    ]

    train_data = dataframe[
        dataframe["date"] < split_date
    ].copy()

    test_data = dataframe[
        dataframe["date"] >= split_date
    ].copy()

    if len(train_data) < MINIMUM_TRAIN_ROWS:
        raise RuntimeError(
            f"Training rows are below "
            f"{MINIMUM_TRAIN_ROWS}."
        )

    if len(test_data) < MINIMUM_TEST_ROWS:
        raise RuntimeError(
            f"Testing rows are below "
            f"{MINIMUM_TEST_ROWS}."
        )

    return train_data, test_data


# ---------------------------------------------------------
# Metrics
# ---------------------------------------------------------

def calculate_metrics(
    actual_price,
    predicted_price,
) -> dict:
    actual_price = np.asarray(
        actual_price,
        dtype=float,
    )

    predicted_price = np.asarray(
        predicted_price,
        dtype=float,
    )

    mae = mean_absolute_error(
        actual_price,
        predicted_price,
    )

    rmse = mean_squared_error(
        actual_price,
        predicted_price,
    ) ** 0.5

    mape = mean_absolute_percentage_error(
        actual_price,
        predicted_price,
    ) * 100

    r2 = r2_score(
        actual_price,
        predicted_price,
    )

    return {
        "mae": round(float(mae), 2),
        "rmse": round(float(rmse), 2),
        "mape_percent": round(
            float(mape),
            2,
        ),
        "r2_score": round(
            float(r2),
            4,
        ),
    }


def calculate_improvement(
    model_mape: float,
    naive_mape: float,
) -> float | None:
    if naive_mape <= 0:
        return None

    improvement = (
        (
            naive_mape
            - model_mape
        )
        / naive_mape
        * 100
    )

    return round(
        float(improvement),
        2,
    )


# ---------------------------------------------------------
# Helpers
# ---------------------------------------------------------

def normalize_filename(
    value: str,
) -> str:
    normalized = re.sub(
        r"[^a-z0-9]+",
        "_",
        value.lower(),
    ).strip("_")

    return normalized or "unknown_mandi"


# ---------------------------------------------------------
# Per-mandi training
# ---------------------------------------------------------

def train_mandi_model(
    mandi_name: str,
    mandi_data: pd.DataFrame,
) -> dict:
    mandi_data = mandi_data.sort_values(
        "date"
    ).copy()

    if len(mandi_data) < MINIMUM_TOTAL_ROWS:
        return {
            "mandi": mandi_name,
            "status": "skipped",
            "training_rows": 0,
            "testing_rows": 0,
            "feature_count": len(MODEL_FEATURE_COLUMNS),
            "reason": (
                f"Only {len(mandi_data)} usable rows. "
                f"Minimum required: "
                f"{MINIMUM_TOTAL_ROWS}."
            ),
        }

    try:
        train_data, test_data = (
            time_based_split(
                mandi_data
            )
        )
    except RuntimeError as exc:
        return {
            "mandi": mandi_name,
            "status": "skipped",
            "training_rows": 0,
            "testing_rows": 0,
            "feature_count": len(MODEL_FEATURE_COLUMNS),
            "reason": str(exc),
        }

    model = build_model()

    x_train = train_data[
        MODEL_FEATURE_COLUMNS
    ]

    y_train_change = train_data[
        TARGET_CHANGE_COLUMN
    ]

    x_test = test_data[
        MODEL_FEATURE_COLUMNS
    ]

    actual_future_price = test_data[
        TARGET_PRICE_COLUMN
    ].to_numpy(dtype=float)

    current_test_price = test_data[
        "average_price"
    ].to_numpy(dtype=float)

    model.fit(
        x_train,
        y_train_change,
    )

    predicted_change = model.predict(
        x_test
    )

    # Prevent extreme model outputs.
    predicted_change = np.clip(
        predicted_change,
        -0.50,
        0.75,
    )

    predicted_future_price = (
        current_test_price
        * (
            1
            + predicted_change
        )
    )

    # Naive baseline:
    # Price after 30 days = current price.
    naive_future_price = (
        current_test_price.copy()
    )

    model_metrics = calculate_metrics(
        actual_future_price,
        predicted_future_price,
    )

    naive_metrics = calculate_metrics(
        actual_future_price,
        naive_future_price,
    )

    improvement_percent = (
        calculate_improvement(
            model_mape=(
                model_metrics[
                    "mape_percent"
                ]
            ),
            naive_mape=(
                naive_metrics[
                    "mape_percent"
                ]
            ),
        )
    )

    model_is_better = (
        model_metrics["mape_percent"]
        < naive_metrics["mape_percent"]
        and improvement_percent is not None
        and improvement_percent
        >= ACCEPTANCE_MIN_IMPROVEMENT_PERCENT
    )

    filename_mandi = normalize_filename(
        mandi_name
    )

    model_file = (
        MODEL_DIR
        / (
            f"maize_{filename_mandi}"
            "_30day_change_model.joblib"
        )
    )

    prediction_file = (
        MODEL_DIR
        / (
            f"maize_{filename_mandi}"
            "_30day_test_predictions.csv"
        )
    )

    prediction_output = test_data[
        [
            "date",
            "mandi",
            "average_price",
            TARGET_PRICE_COLUMN,
            TARGET_CHANGE_COLUMN,
        ]
    ].copy()

    prediction_output[
        "predicted_change_30d"
    ] = predicted_change

    prediction_output[
        "predicted_price_30d"
    ] = predicted_future_price

    prediction_output[
        "naive_price_30d"
    ] = naive_future_price

    prediction_output[
        "model_absolute_error"
    ] = np.abs(
        predicted_future_price
        - actual_future_price
    )

    prediction_output[
        "naive_absolute_error"
    ] = np.abs(
        naive_future_price
        - actual_future_price
    )

    prediction_output.to_csv(
        prediction_file,
        index=False,
        encoding="utf-8",
    )

    if model_is_better:
        top_feature_importances = [
            {
                "feature": feature_name,
                "importance": round(
                    float(importance),
                    8,
                ),
            }
            for feature_name, importance in sorted(
                zip(
                    MODEL_FEATURE_COLUMNS,
                    model.feature_importances_,
                ),
                key=lambda item: item[1],
                reverse=True,
            )[:15]
        ]

        model_payload = {
            "commodity": "MAIZE",
            "mandi": mandi_name,
            "horizon_days": (
                HORIZON_DAYS
            ),
            "target_type": (
                "percentage_change"
            ),
            "feature_columns": (
                MODEL_FEATURE_COLUMNS
            ),
            "model": model,
        }

        joblib.dump(
            model_payload,
            model_file,
        )

        status = "accepted"
        saved_model_file = str(
            model_file
        )
    else:
        status = "rejected"
        saved_model_file = None

        if model_file.exists():
            model_file.unlink()

    return {
        "mandi": mandi_name,
        "status": status,
        "total_usable_rows": len(
            mandi_data
        ),
        "training_rows": len(
            train_data
        ),
        "testing_rows": len(
            test_data
        ),
        "feature_count": len(
            MODEL_FEATURE_COLUMNS
        ),
        "train_start_date": (
            train_data["date"]
            .min()
            .date()
            .isoformat()
        ),
        "train_end_date": (
            train_data["date"]
            .max()
            .date()
            .isoformat()
        ),
        "test_start_date": (
            test_data["date"]
            .min()
            .date()
            .isoformat()
        ),
        "test_end_date": (
            test_data["date"]
            .max()
            .date()
            .isoformat()
        ),
        "xgboost": model_metrics,
        "naive_baseline": naive_metrics,
        "mape_improvement_percent": (
            improvement_percent
        ),
        "model_file": (
            saved_model_file
        ),
        "prediction_file": str(
            prediction_file
        ),
        **(
            {
                "top_15_feature_importances": (
                    top_feature_importances
                )
            }
            if status == "accepted"
            else {}
        ),
    }


# ---------------------------------------------------------
# Main
# ---------------------------------------------------------

def main() -> None:
    MODEL_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    print(
        "Feature mode: "
        + (
            "reduced"
            if USE_REDUCED_FEATURE_SET
            else "full"
        )
    )

    print(
        "Minimum acceptance improvement: "
        f"{ACCEPTANCE_MIN_IMPROVEMENT_PERCENT:.1f}%"
    )

    dataframe = load_training_data()

    dataframe = dataframe[
        dataframe["mandi"].isin(
            ALLOWED_MANDIS
        )
    ].copy()

    print(
        f"Loaded training rows: "
        f"{len(dataframe)}"
    )

    print(
        f"Available mandis: "
        f"{dataframe['mandi'].nunique()}"
    )

    print(
        f"Date range: "
        f"{dataframe['date'].min().date()} "
        f"to "
        f"{dataframe['date'].max().date()}"
    )

    print("")
    print(
        "Training separate 30-day "
        "percentage-change models..."
    )

    reports = {}

    for mandi_name in ALLOWED_MANDIS:
        mandi_data = dataframe[
            dataframe["mandi"] == mandi_name
        ].copy()

        result = train_mandi_model(
            mandi_name=mandi_name,
            mandi_data=mandi_data,
        )

        reports[mandi_name] = result

        print("")
        print(
            f"Mandi: {mandi_name}"
        )

        print(
            f"Status: "
            f"{result['status']}"
        )

        print(
            f"Training rows: "
            f"{result['training_rows']}"
        )

        print(
            f"Testing rows: "
            f"{result['testing_rows']}"
        )

        print(
            f"Feature count: "
            f"{result['feature_count']}"
        )

        if result["status"] == "skipped":
            print(
                f"Reason: "
                f"{result['reason']}"
            )
            continue

        print(
            f"XGBoost MAPE: "
            f"{result['xgboost']['mape_percent']}%"
        )

        print(
            f"Naive MAPE: "
            f"{result['naive_baseline']['mape_percent']}%"
        )

        print(
            f"Improvement: "
            f"{result['mape_improvement_percent']}%"
        )

        if result["status"] == "accepted":
            print(
                "Model accepted and saved."
            )
        else:
            print(
                "Model rejected because it did not beat "
                "the naive baseline by the required threshold."
            )

    accepted_count = sum(
        1
        for result in reports.values()
        if result["status"] == "accepted"
    )

    rejected_count = sum(
        1
        for result in reports.values()
        if result["status"] == "rejected"
    )

    skipped_count = sum(
        1
        for result in reports.values()
        if result["status"] == "skipped"
    )

    final_report = {
        "commodity": "MAIZE",
        "horizon_days": HORIZON_DAYS,
        "target_type": (
            "percentage_change"
        ),
        "acceptance_min_improvement_percent": (
            ACCEPTANCE_MIN_IMPROVEMENT_PERCENT
        ),
        "total_mandis": len(
            reports
        ),
        "accepted_models": (
            accepted_count
        ),
        "rejected_models": (
            rejected_count
        ),
        "skipped_models": (
            skipped_count
        ),
        "mandi_results": reports,
    }

    with METRICS_FILE.open(
        mode="w",
        encoding="utf-8",
    ) as metrics_file:
        json.dump(
            final_report,
            metrics_file,
            indent=2,
        )

    print("")
    print(
        "Per-mandi 30-day training "
        "complete."
    )

    print(
        f"Accepted models: "
        f"{accepted_count}"
    )

    print(
        f"Rejected models: "
        f"{rejected_count}"
    )

    print(
        f"Skipped models: "
        f"{skipped_count}"
    )

    print(
        f"Metrics saved: "
        f"{METRICS_FILE}"
    )


if __name__ == "__main__":
    main()

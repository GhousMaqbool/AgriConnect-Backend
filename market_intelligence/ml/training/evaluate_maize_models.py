import json
from pathlib import Path

import joblib
import pandas as pd
from sklearn.metrics import (
    mean_absolute_error,
    mean_absolute_percentage_error,
    mean_squared_error,
    r2_score,
)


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
)

OUTPUT_FILE = MODEL_DIR / "maize_evaluation_report.json"

HORIZONS = [5, 10, 30]

TEST_RATIO = 0.20

FEATURE_COLUMNS = [
    "mandi",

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

def calculate_metrics(actual, predicted) -> dict:
    mae = mean_absolute_error(actual, predicted)
    rmse = mean_squared_error(actual, predicted) ** 0.5
    mape = mean_absolute_percentage_error(
        actual,
        predicted,
    ) * 100
    r2 = r2_score(actual, predicted)

    return {
        "mae": round(float(mae), 2),
        "rmse": round(float(rmse), 2),
        "mape_percent": round(float(mape), 2),
        "r2_score": round(float(r2), 4),
    }


def time_based_split(
    dataframe: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    unique_dates = sorted(
        dataframe["date"].dropna().unique()
    )

    split_index = int(
        len(unique_dates) * (1 - TEST_RATIO)
    )

    split_index = max(
        1,
        min(split_index, len(unique_dates) - 1),
    )

    split_date = unique_dates[split_index]

    train_data = dataframe[
        dataframe["date"] < split_date
    ].copy()

    test_data = dataframe[
        dataframe["date"] >= split_date
    ].copy()

    return train_data, test_data


def evaluate_horizon(
    dataframe: pd.DataFrame,
    horizon: int,
) -> dict:
    target_column = f"target_{horizon}_days"

    horizon_data = dataframe.dropna(
        subset=[target_column]
    ).copy()

    _, test_data = time_based_split(horizon_data)

    model_file = (
        MODEL_DIR
        / f"maize_{horizon}_day_model.joblib"
    )

    if not model_file.exists():
        raise FileNotFoundError(
            f"Model not found: {model_file}"
        )

    model = joblib.load(model_file)

    x_test = test_data[FEATURE_COLUMNS]
    y_test = test_data[target_column]

    xgb_predictions = model.predict(x_test)

    # Naive baseline:
    # Future price = current price
    naive_predictions = test_data[
        "average_price"
    ].to_numpy()

    xgb_metrics = calculate_metrics(
        y_test,
        xgb_predictions,
    )

    naive_metrics = calculate_metrics(
        y_test,
        naive_predictions,
    )

    if naive_metrics["mape_percent"] == 0:
        improvement_percent = None
    else:
        improvement_percent = round(
            (
                naive_metrics["mape_percent"]
                - xgb_metrics["mape_percent"]
            )
            / naive_metrics["mape_percent"]
            * 100,
            2,
        )

    mandi_reports = {}

    for mandi_name, mandi_data in test_data.groupby(
        "mandi"
    ):
        mandi_indices = mandi_data.index

        mandi_actual = y_test.loc[mandi_indices]

        mandi_xgb_predictions = model.predict(
            mandi_data[FEATURE_COLUMNS]
        )

        mandi_naive_predictions = mandi_data[
            "average_price"
        ].to_numpy()

        mandi_reports[mandi_name] = {
            "rows": len(mandi_data),
            "xgboost": calculate_metrics(
                mandi_actual,
                mandi_xgb_predictions,
            ),
            "naive": calculate_metrics(
                mandi_actual,
                mandi_naive_predictions,
            ),
        }

    return {
        "horizon_days": horizon,
        "test_rows": len(test_data),
        "test_start_date": (
            test_data["date"].min().date().isoformat()
        ),
        "test_end_date": (
            test_data["date"].max().date().isoformat()
        ),
        "xgboost": xgb_metrics,
        "naive_baseline": naive_metrics,
        "mape_improvement_percent": improvement_percent,
        "mandi_wise": mandi_reports,
    }


def main() -> None:
    if not DATA_FILE.exists():
        raise FileNotFoundError(
            f"Training data not found: {DATA_FILE}"
        )

    dataframe = pd.read_csv(
        DATA_FILE,
        parse_dates=["date"],
    )

    dataframe["arrival_quantity"] = (
        dataframe["arrival_quantity"].fillna(0)
    )

    evaluation_report = {}

    for horizon in HORIZONS:
        result = evaluate_horizon(
            dataframe=dataframe,
            horizon=horizon,
        )

        evaluation_report[
            f"{horizon}_day"
        ] = result

        print("")
        print(f"{horizon}-day evaluation")
        print("---------------------")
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

        print("Mandi-wise MAPE:")

        for mandi_name, mandi_result in (
            result["mandi_wise"].items()
        ):
            print(
                f"- {mandi_name}: "
                f"XGB={mandi_result['xgboost']['mape_percent']}%, "
                f"Naive={mandi_result['naive']['mape_percent']}%"
            )

    with OUTPUT_FILE.open(
        mode="w",
        encoding="utf-8",
    ) as report_file:
        json.dump(
            evaluation_report,
            report_file,
            indent=2,
        )

    print("")
    print("Evaluation complete.")
    print(f"Report saved: {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
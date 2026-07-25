import json
from decimal import Decimal
from pathlib import Path
from typing import Optional

import joblib
import pandas as pd

from market_intelligence.ml.training.build_features import (
    INFERENCE_FEATURE_COLUMNS,
    build_latest_inference_feature_row,
)
from market_intelligence.models import MarketPrice


PROJECT_ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = (
    PROJECT_ROOT
    / "market_intelligence"
    / "ml"
    / "models"
    / "maize_30day_by_mandi"
)
METRICS_FILE = MODEL_DIR / "maize_30day_model_metrics.json"

SUPPORTED_MANDIS = (
    "Sahiwal",
    "Okara",
    "PakPattan",
    "ArifWala",
    "Chichawatni",
)


class PricePredictor:
    """Provide accepted-model or naive 30-day maize forecasts."""

    @staticmethod
    def _convert_to_40kg(
        value: Optional[Decimal],
    ) -> Optional[Decimal]:
        if value is None:
            return None

        return round(
            Decimal(value) * Decimal("0.40"),
            2,
        )

    @staticmethod
    def _canonical_mandi_name(
        mandi_name: str,
    ) -> Optional[str]:
        normalized_name = mandi_name.strip().casefold()

        for supported_name in SUPPORTED_MANDIS:
            if supported_name.casefold() == normalized_name:
                return supported_name

        return None

    @staticmethod
    def _load_metrics() -> dict:
        with METRICS_FILE.open(
            mode="r",
            encoding="utf-8",
        ) as metrics_file:
            return json.load(metrics_file)

    @staticmethod
    def _load_history(
        mandi_name: str,
    ) -> pd.DataFrame:
        rows = list(
            MarketPrice.objects.filter(
                commodity__code="MAIZE",
                mandi__name__iexact=mandi_name,
                source="AMIS",
                average_price__gt=0,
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
            .order_by("price_date")
        )

        history = pd.DataFrame(rows)

        if history.empty:
            return history

        return history.rename(
            columns={
                "price_date": "date",
                "commodity__code": "commodity_code",
                "mandi__name": "mandi",
            }
        )

    @staticmethod
    def _fair_price_advice(
        predicted_change_percent: Optional[float],
        forecast_method: str,
    ) -> tuple[str, str]:
        if (
            forecast_method != "accepted_model"
            or predicted_change_percent is None
        ):
            return (
                "unavailable",
                "Reliable AI advice is unavailable because an "
                "accepted model forecast is not available.",
            )

        if predicted_change_percent <= -5:
            return (
                "sell_now",
                "Price is expected to decrease over the next 30 days.",
            )

        if predicted_change_percent >= 5:
            return (
                "hold",
                "Price is expected to increase over the next 30 days.",
            )

        return (
            "stable",
            "Price is expected to remain relatively stable over the "
            "next 30 days.",
        )

    def _response(
        self,
        mandi_name: str,
        commodity_code: str,
        current_price: Optional[Decimal],
        predicted_price: Optional[Decimal],
        predicted_change_percent: Optional[float],
        forecast_method: str,
        model_status: str,
        reason: Optional[str],
        latest_price_date,
    ) -> dict:
        fair_price_advice, advice_reason = self._fair_price_advice(
            predicted_change_percent,
            forecast_method,
        )

        return {
            "mandi": mandi_name,
            "commodity": commodity_code,
            "current_price_100kg": current_price,
            "current_price_40kg": self._convert_to_40kg(
                current_price
            ),
            "predicted_price_30d_100kg": predicted_price,
            "predicted_price_30d_40kg": self._convert_to_40kg(
                predicted_price
            ),
            "predicted_change_percent": predicted_change_percent,
            "forecast_method": forecast_method,
            "model_status": model_status,
            "reason": reason,
            "fair_price_advice": fair_price_advice,
            "advice_reason": advice_reason,
            "latest_price_date": (
                pd.Timestamp(latest_price_date)
                .date()
                .isoformat()
                if latest_price_date is not None
                else None
            ),
        }

    def _naive_response(
        self,
        mandi_name: str,
        current_price: Optional[Decimal],
        latest_price_date,
        model_status: str,
        reason: str,
    ) -> dict:
        return self._response(
            mandi_name=mandi_name,
            commodity_code="MAIZE",
            current_price=current_price,
            predicted_price=current_price,
            predicted_change_percent=0.0,
            forecast_method="naive",
            model_status=model_status,
            reason=reason,
            latest_price_date=latest_price_date,
        )

    def predict(
        self,
        commodity_code: str,
        mandi_name: str,
        prediction_days: int = 30,
    ) -> dict:
        commodity_code = commodity_code.strip().upper()
        requested_mandi = mandi_name.strip()
        canonical_mandi = self._canonical_mandi_name(
            requested_mandi
        )

        if commodity_code != "MAIZE":
            return self._response(
                mandi_name=requested_mandi,
                commodity_code=commodity_code,
                current_price=None,
                predicted_price=None,
                predicted_change_percent=None,
                forecast_method="unsupported",
                model_status="unsupported_commodity",
                reason="Only MAIZE forecasting is supported.",
                latest_price_date=None,
            )

        if canonical_mandi is None:
            return self._response(
                mandi_name=requested_mandi,
                commodity_code="MAIZE",
                current_price=None,
                predicted_price=None,
                predicted_change_percent=None,
                forecast_method="unsupported",
                model_status="unsupported_mandi",
                reason=(
                    "No 30-day maize forecast is configured for "
                    "the requested mandi."
                ),
                latest_price_date=None,
            )

        try:
            metrics = self._load_metrics()
            metrics_error = None
        except (OSError, ValueError, TypeError) as exc:
            metrics = {}
            metrics_error = (
                "Model metrics are missing or invalid: "
                f"{exc}"
            )

        history = self._load_history(canonical_mandi)

        if history.empty:
            return self._naive_response(
                mandi_name=canonical_mandi,
                current_price=None,
                latest_price_date=None,
                model_status="insufficient_history",
                reason="No valid MAIZE price history is available.",
            )

        latest_history_row = history.iloc[-1]
        latest_current_price = Decimal(
            str(latest_history_row["average_price"])
        )
        latest_price_date = latest_history_row["date"]

        if prediction_days != 30:
            return self._naive_response(
                mandi_name=canonical_mandi,
                current_price=latest_current_price,
                latest_price_date=latest_price_date,
                model_status="unsupported_horizon",
                reason="Only a 30-day forecast horizon is supported.",
            )

        if metrics_error:
            return self._naive_response(
                mandi_name=canonical_mandi,
                current_price=latest_current_price,
                latest_price_date=latest_price_date,
                model_status="metrics_unavailable",
                reason=metrics_error,
            )

        mandi_metrics = metrics.get(
            "mandi_results",
            {},
        ).get(canonical_mandi)

        if not mandi_metrics:
            return self._naive_response(
                mandi_name=canonical_mandi,
                current_price=latest_current_price,
                latest_price_date=latest_price_date,
                model_status="model_unavailable",
                reason="No model evaluation metadata exists for this mandi.",
            )

        model_status = mandi_metrics.get(
            "status",
            "unknown",
        )

        if model_status != "accepted":
            return self._naive_response(
                mandi_name=canonical_mandi,
                current_price=latest_current_price,
                latest_price_date=latest_price_date,
                model_status=model_status,
                reason=(
                    "The mandi model was not accepted; using the "
                    "naive baseline."
                ),
            )

        try:
            model_file_value = mandi_metrics.get("model_file")

            if not model_file_value:
                raise ValueError(
                    "Accepted model metadata has no model file."
                )

            model_file = MODEL_DIR / Path(
                model_file_value
            ).name
            model_payload = joblib.load(model_file)

            if not isinstance(model_payload, dict):
                raise ValueError("Model payload is not a dictionary.")

            expected_metadata = {
                "commodity": "MAIZE",
                "mandi": canonical_mandi,
                "horizon_days": 30,
                "target_type": "percentage_change",
            }

            for key, expected_value in expected_metadata.items():
                if model_payload.get(key) != expected_value:
                    raise ValueError(
                        f"Model metadata mismatch for {key}."
                    )

            if model_payload.get("feature_columns") != (
                INFERENCE_FEATURE_COLUMNS
            ):
                raise ValueError(
                    "Model feature columns do not match the "
                    "inference feature contract."
                )

            model = model_payload.get("model")

            if model is None:
                raise ValueError("Model payload has no estimator.")
        except Exception as exc:
            return self._naive_response(
                mandi_name=canonical_mandi,
                current_price=latest_current_price,
                latest_price_date=latest_price_date,
                model_status="accepted",
                reason=f"Accepted model could not be loaded: {exc}",
            )

        try:
            feature_row = build_latest_inference_feature_row(
                history
            )
            feature_frame = pd.DataFrame(
                [feature_row.to_dict()],
                columns=INFERENCE_FEATURE_COLUMNS,
            )

            current_price = Decimal(
                str(feature_row["average_price"])
            )
            latest_price_date = feature_row.name

            predicted_change = float(
                model.predict(feature_frame)[0]
            )
            predicted_change = max(
                -0.50,
                min(0.75, predicted_change),
            )
            predicted_price = round(
                current_price
                * (
                    Decimal("1")
                    + Decimal(str(predicted_change))
                ),
                2,
            )
        except Exception as exc:
            return self._naive_response(
                mandi_name=canonical_mandi,
                current_price=latest_current_price,
                latest_price_date=latest_price_date,
                model_status="accepted",
                reason=f"Insufficient or invalid inference history: {exc}",
            )

        return self._response(
            mandi_name=canonical_mandi,
            commodity_code="MAIZE",
            current_price=current_price,
            predicted_price=predicted_price,
            predicted_change_percent=round(
                predicted_change * 100,
                2,
            ),
            forecast_method="accepted_model",
            model_status="accepted",
            reason=None,
            latest_price_date=latest_price_date,
        )

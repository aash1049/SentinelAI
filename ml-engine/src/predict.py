import joblib
import numpy as np
import pandas as pd
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
MODEL_PATH = BASE_DIR / "models" / "anomaly_model.joblib"
SCALER_PATH = BASE_DIR / "models" / "scaler.joblib"

FEATURES = [
    "request_rate",
    "avg_response_time",
    "error_rate",
    "cpu_usage",
]

model = joblib.load(MODEL_PATH)
scaler = joblib.load(SCALER_PATH)


def detect_anomaly(metrics: dict) -> dict:
    missing = [key for key in FEATURES if key not in metrics]
    if missing:
        raise ValueError(f"Missing metrics: {missing}")

    values = np.array(
        [[float(metrics[key]) for key in FEATURES]],
        dtype=float,
    )

    if not np.isfinite(values).all():
        raise ValueError("Metrics must contain finite numbers.")

    if (values < 0).any():
        raise ValueError("Metrics cannot be negative.")

    scaled_values = scaler.transform(pd.DataFrame(values, columns=FEATURES))

    prediction = int(model.predict(scaled_values)[0])
    score = float(model.decision_function(scaled_values)[0])

    return {
        "status": "ANOMALY" if prediction == -1 else "NORMAL",
        "anomaly_score": round(score, 4),
        "metrics": dict(zip(FEATURES, values[0].tolist())),
    }


if __name__ == "__main__":
    test_metrics = {
        "request_rate": 180,
        "avg_response_time": 3.5,
        "error_rate": 0.35,
        "cpu_usage": 90,
    }

    print(detect_anomaly(test_metrics))

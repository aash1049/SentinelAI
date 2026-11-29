import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
ML_SOURCE = PROJECT_ROOT / "ml-engine" / "src"

if str(ML_SOURCE) not in sys.path:
    sys.path.insert(0, str(ML_SOURCE))

from live_monitor import collect_live_metrics
from predict import detect_anomaly


def run_ml_detection():
    metrics = collect_live_metrics()

    # Avoid false positives when there is no application traffic.
    if metrics["request_rate"] <= 0:
        return {
            "metrics": metrics,
            "prediction": {
                "status": "NORMAL",
                "anomaly_score": 0.0,
                "message": "Insufficient application traffic for anomaly detection.",
            },
        }

    prediction = detect_anomaly(metrics)

    return {
        "metrics": metrics,
        "prediction": prediction,
    }


def detect_supplied_metrics(metrics):
    return detect_anomaly(metrics)

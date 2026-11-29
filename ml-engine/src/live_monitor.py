import requests
import psutil
from predict import detect_anomaly

PROMETHEUS_URL = "http://localhost:9090/api/v1/query"


def get_prometheus_value(query):
    response = requests.get(
        PROMETHEUS_URL,
        params={"query": query},
        timeout=10,
    )
    response.raise_for_status()

    result = response.json()

    if result["status"] != "success":
        raise RuntimeError("Prometheus query failed.")

    values = result["data"]["result"]

    if not values:
        return 0.0

    return float(values[0]["value"][1])


def collect_live_metrics():
    window = "[5m]"

    request_rate = get_prometheus_value(
        f"sum(rate(demo_requests_total{window}))"
    )

    duration_sum = get_prometheus_value(
        f"sum(rate(demo_request_duration_seconds_sum{window}))"
    )

    request_count = get_prometheus_value(
        f"sum(rate(demo_request_duration_seconds_count{window}))"
    )

    error_rate_value = get_prometheus_value(
        f"sum(rate(demo_errors_total{window}))"
    )

    avg_response_time = (
        duration_sum / request_count
        if request_count > 0 else 0.0
    )

    error_rate = (
        error_rate_value / request_rate
        if request_rate > 0 else 0.0
    )

    cpu_usage = psutil.cpu_percent(interval=1)

    return {
        "request_rate": request_rate,
        "avg_response_time": avg_response_time,
        "error_rate": error_rate,
        "cpu_usage": cpu_usage,
    }


if __name__ == "__main__":
    print("Collecting live application metrics...")

    try:
        metrics = collect_live_metrics()

        print("\nLIVE METRICS:")
        for name, value in metrics.items():
            print(f"{name}: {value:.4f}")

        print("\nML ANOMALY DETECTION:")
        print(detect_anomaly(metrics))

    except (requests.RequestException, RuntimeError, ValueError) as error:
        print(f"Monitoring error: {error}")

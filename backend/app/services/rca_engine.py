
import re
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from app.models.incident import Incident


PROJECT_ROOT = Path(__file__).resolve().parents[3]
LOG_FILE = PROJECT_ROOT / "logs" / "sample-app.log"

PROMETHEUS_URL = "http://localhost:9090/api/v1/query"

LOG_TIMESTAMP_PATTERN = re.compile(
    r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3})"
)

HTTP_ERROR_PATTERN = re.compile(
    r"\b(?:GET|POST|PUT|DELETE|PATCH)\s+(\S+)\s+-\s+Status:\s*500\b"
)


def normalize_datetime(value):
    """Convert a datetime into timezone-aware UTC."""
    if value is None:
        return None

    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)

    return value.astimezone(timezone.utc)


def parse_log_timestamp(line):
    """Extract the timestamp from a sample application log line."""
    match = LOG_TIMESTAMP_PATTERN.match(line)

    if not match:
        return None

    try:
        parsed = datetime.strptime(
            match.group(1),
            "%Y-%m-%d %H:%M:%S,%f",
        )

        # Sample application logs use UTC timestamps.
        return parsed.replace(tzinfo=timezone.utc)

    except ValueError:
        return None


def query_prometheus(query: str, at_time=None):
    """Fetch one instant metric from Prometheus."""
    try:
        params = {"query": query}

        if at_time is not None:
            params["time"] = normalize_datetime(at_time).isoformat()

        response = requests.get(
            PROMETHEUS_URL,
            params=params,
            timeout=5,
        )
        response.raise_for_status()

        payload = response.json()

        if payload.get("status") != "success":
            return None

        results = payload.get("data", {}).get("result", [])

        if not results:
            return None

        value = float(results[0]["value"][1])

        if not math.isfinite(value):
            return None

        return value

    except (
        requests.RequestException,
        ValueError,
        KeyError,
        TypeError,
    ):
        return None


def query_prometheus_series(query: str, at_time=None):
    """Fetch endpoint-level metric series from Prometheus."""
    try:
        params = {"query": query}

        if at_time is not None:
            params["time"] = normalize_datetime(at_time).isoformat()

        response = requests.get(
            PROMETHEUS_URL,
            params=params,
            timeout=5,
        )
        response.raise_for_status()

        payload = response.json()

        if payload.get("status") != "success":
            return []

        results = payload.get("data", {}).get("result", [])
        series = []

        for item in results:
            endpoint = item.get("metric", {}).get("endpoint")
            value = float(item["value"][1])

            if endpoint and math.isfinite(value):
                series.append({
                    "endpoint": endpoint,
                    "value": value,
                })

        return series

    except (
        requests.RequestException,
        ValueError,
        KeyError,
        TypeError,
    ):
        return []


def collect_endpoint_metrics(at_time=None):
    """Collect request rate and average latency per endpoint."""

    request_rates = query_prometheus_series(
        'sum by (endpoint) (rate(demo_requests_total[5m]))',
        at_time,
    )

    response_times = query_prometheus_series(
        'sum by (endpoint) (rate(demo_request_duration_seconds_sum[5m])) '
        '/ sum by (endpoint) '
        '(rate(demo_request_duration_seconds_count[5m]))',
        at_time,
    )

    return {
        "request_rates": request_rates,
        "average_response_times": response_times,
    }


def collect_metrics(at_time=None):
    """Collect application metrics at a specified time."""

    return {
        "observed_at": (
            normalize_datetime(at_time).isoformat()
            if at_time is not None
            else datetime.now(timezone.utc).isoformat()
        ),
        "request_rate": query_prometheus(
            'sum(rate(demo_requests_total[5m]))',
            at_time,
        ),
        "average_response_time": query_prometheus(
            'sum(rate(demo_request_duration_seconds_sum[5m])) '
            '/ sum(rate(demo_request_duration_seconds_count[5m]))',
            at_time,
        ),
        "error_rate": query_prometheus(
            'sum(rate(demo_errors_total[5m]))',
            at_time,
        ),
        "endpoint_metrics": collect_endpoint_metrics(at_time),
    }


def collect_relevant_logs(
    incident_time=None,
    window_minutes=5,
    limit=5000,
):
    """Find error log events close to the incident timestamp."""

    if not LOG_FILE.exists():
        return {
            "available": False,
            "matched_logs": [],
            "matched_event_count": 0,
            "historical_error_count": 0,
            "incident_window": None,
            "message": "Application log file was not found.",
        }

    try:
        lines = LOG_FILE.read_text(
            encoding="utf-8",
            errors="replace",
        ).splitlines()[-limit:]

        # Group traceback lines with their following timestamped event.
        events = []
        pending_lines = []
        current_event = None

        for line in lines:
            timestamp = parse_log_timestamp(line)

            if timestamp is not None:
                if current_event is not None:
                    events.append(current_event)

                current_event = {
                    "timestamp": timestamp,
                    "lines": pending_lines + [line],
                }

                pending_lines = []

            elif current_event is not None:
                current_event["lines"].append(line)

            else:
                pending_lines.append(line)

        if current_event is not None:
            events.append(current_event)

        incident_time = normalize_datetime(incident_time)

        if incident_time is None:
            return {
                "available": True,
                "matched_logs": [],
                "matched_event_count": 0,
                "historical_error_count": 0,
                "incident_window": None,
                "message": (
                    "Incident timestamp is unavailable. "
                    "Logs could not be time-correlated."
                ),
            }

        window_start = incident_time - timedelta(
            minutes=window_minutes
        )

        window_end = incident_time + timedelta(minutes=1)

        matching_events = []
        historical_error_count = 0

        for event in events:
            event_text = "\n".join(event["lines"])

            is_error = (
                "Status: 500" in event_text
                or "RuntimeError:" in event_text
                or "Traceback (most recent call last)" in event_text
            )

            if not is_error:
                continue

            timestamp = event["timestamp"]

            if window_start <= timestamp <= window_end:
                matching_events.append(event)

            else:
                historical_error_count += 1

        matched_logs = []

        for event in matching_events:
            matched_logs.extend(event["lines"])

        return {
            "available": True,
            "matched_logs": matched_logs[-100:],
            "matched_event_count": len(matching_events),
            "historical_error_count": historical_error_count,
            "incident_window": {
                "start": window_start.isoformat(),
                "end": window_end.isoformat(),
            },
            "message": (
                "Logs filtered using the incident timestamp."
            ),
        }

    except OSError:
        return {
            "available": False,
            "matched_logs": [],
            "matched_event_count": 0,
            "historical_error_count": 0,
            "incident_window": None,
            "message": "Application logs could not be read.",
        }


def generate_rca(incident: Incident):
    """Generate a time-correlated, evidence-based RCA report."""

    incident_time = normalize_datetime(
        getattr(incident, "created_at", None)
    )

    metrics = collect_metrics(incident_time)

    logs = collect_relevant_logs(
        incident_time=incident_time,
        window_minutes=5,
    )

    matched_logs = logs["matched_logs"]

    error_logs = [
        line for line in matched_logs
        if "Status: 500" in line or "RuntimeError:" in line
    ]

    affected_endpoints = []

    for line in error_logs:
        match = HTTP_ERROR_PATTERN.search(line)

        if match:
            endpoint = match.group(1)

            if endpoint not in affected_endpoints:
                affected_endpoints.append(endpoint)

    exception_names = []

    for line in matched_logs:
        match = re.search(
            r"([A-Za-z_][A-Za-z0-9_]*Error):",
            line,
        )

        if match:
            exception_names.append(match.group(1))

    likely_exception = (
        exception_names[-1] if exception_names else None
    )

    average_latency = metrics["average_response_time"]
    error_rate = metrics["error_rate"]
    request_rate = metrics["request_rate"]

    matching_log_events = logs["matched_event_count"]

    if error_logs:
        endpoint_summary = (
            ", ".join(affected_endpoints)
            if affected_endpoints
            else "an unidentified endpoint"
        )

        likely_cause = (
            f"HTTP 500 failures were recorded on {endpoint_summary} "
            "within the incident observation window."
        )

        if likely_exception:
            likely_cause += (
                f" The associated exception was {likely_exception}."
            )

        if error_rate is not None and error_rate > 0:
            confidence = "high"
            corroboration = (
                "Matching log errors and Prometheus error metrics "
                "support this finding."
            )

        else:
            confidence = "medium"
            corroboration = (
                "Log evidence was found, but Prometheus error metrics "
                "did not independently confirm the failure."
            )

        impact = (
            "HTTP 500 responses were recorded during the incident "
            "window. Some associated requests may have failed."
        )

        recommendations = [
            "Inspect the matched traceback and identify the failing code.",
            "Reproduce the affected endpoint in a development environment.",
            "Review recent code and dependency changes.",
            "Verify the endpoint after applying an approved fix.",
        ]

    elif error_rate is not None and error_rate > 0:
        likely_cause = (
            "Prometheus reports application errors during the "
            "incident observation window, but matching error logs "
            "were not found."
        )

        confidence = "medium"
        corroboration = (
            "Metric evidence is available, but matching log evidence "
            "is missing."
        )

        impact = (
            "Application errors were reported by Prometheus "
            "during the incident window."
        )

        recommendations = [
            "Inspect application logs around the incident timestamp.",
            "Identify which endpoints generated the errors.",
            "Check log collection and monitoring availability.",
        ]

    elif average_latency is not None and average_latency > 1.0:
        likely_cause = (
            "Elevated average application response time was observed "
            "around the incident timestamp."
        )

        confidence = "medium"
        corroboration = (
            "Historical latency metrics indicate a possible "
            "performance problem."
        )

        impact = (
            "Slow responses may have affected application "
            "responsiveness during the incident window."
        )

        recommendations = [
            "Inspect endpoint-level latency metrics.",
            "Check database and external dependency response times.",
            "Compare application latency with normal operating levels.",
        ]

    elif request_rate is not None and request_rate <= 0:
        likely_cause = (
            "No application traffic was recorded in the queried "
            "incident observation window."
        )

        confidence = "low"
        corroboration = (
            "No traffic was available to establish a performance "
            "or error-related root cause."
        )

        impact = (
            "The available metrics do not show application traffic "
            "during the queried window."
        )

        recommendations = [
            "Verify that the application was running at the incident time.",
            "Check the Prometheus scrape target and metric retention.",
            "Generate representative traffic before further testing.",
        ]

    else:
        likely_cause = (
            "Available time-correlated logs and metrics do not "
            "establish a specific root cause."
        )

        confidence = "low"
        corroboration = (
            "Evidence is insufficient or unavailable for a reliable "
            "root-cause conclusion."
        )

        impact = (
            "The incident requires further investigation because "
            "available evidence is inconclusive."
        )

        recommendations = [
            "Inspect application logs around the incident timestamp.",
            "Verify Prometheus historical data availability.",
            "Compare the incident time with recent deployments.",
            "Collect additional evidence before concluding the cause.",
        ]

    evidence = {
        "incident": {
            "id": incident.id,
            "title": incident.title,
            "severity": incident.severity,
            "source": incident.source,
            "created_at": (
                incident_time.isoformat()
                if incident_time is not None
                else None
            ),
        },
        "prometheus_metrics": metrics,
        "log_analysis": logs,
        "affected_endpoints": affected_endpoints,
        "exception_type": likely_exception,
        "matching_log_events": matching_log_events,
        "historical_error_events": logs["historical_error_count"],
        "evidence_assessment": corroboration,
        "analysis_method": "time_correlated_rule_based_evidence_analysis",
    }

    return {
        "likely_cause": likely_cause,
        "evidence": evidence,
        "impact": impact,
        "recommendations": recommendations,
        "confidence": confidence,
    }

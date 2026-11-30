
import logging
import re
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from app.models.incident import Incident
from app.services.github_service import collect_github_changes


logger = logging.getLogger("sentinelai")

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


def _collect_github_evidence(incident_time) -> dict:
    """Safely collect read-only GitHub commit evidence for the incident."""
    try:
        return collect_github_changes(incident_time=incident_time)
    except Exception:
        logger.warning("Unexpected error while collecting GitHub evidence for RCA")
        return {
            "available": False,
            "enabled": False,
            "configured": False,
            "repository": None,
            "branch": None,
            "reason": "unexpected_error",
            "message": "GitHub change correlation failed unexpectedly.",
            "incident_window": None,
            "limits": None,
            "commits": [],
            "commit_count": 0,
            "correlated_commit_count": 0,
            "commits_truncated": False,
            "changed_files": [],
        }


def _format_commit_timing(minutes_before) -> str:
    """Describe commit timing relative to the incident timestamp."""
    if minutes_before is None:
        return "at an unknown time relative to the incident"
    if minutes_before >= 0:
        return f"{minutes_before:.2f} minutes before the incident"
    return (
        f"{abs(minutes_before):.2f} minutes after the incident timestamp "
        "(within the observation buffer)"
    )


def summarize_github_correlation(github_changes: dict) -> dict:
    """Summarize commit time proximity and changed-file metadata without claiming causality."""
    available = bool(github_changes.get("available"))
    repository = github_changes.get("repository")
    branch = github_changes.get("branch")
    reason = github_changes.get("reason")
    commits = github_changes.get("commits") or []
    commit_count = int(github_changes.get("commit_count", len(commits)) or 0)
    correlated_count = int(github_changes.get("correlated_commit_count", 0) or 0)

    if not available:
        fallback_message = (
            github_changes.get("message")
            or "GitHub commit correlation was unavailable."
        )
        return {
            "available": False,
            "repository": repository,
            "branch": branch,
            "reason": reason,
            "commit_count": 0,
            "correlated_commit_count": 0,
            "recent_commits": [],
            "relevant_changed_files": [],
            "time_proximity_summary": (
                f"GitHub change correlation was unavailable ({fallback_message})."
            ),
            "time_proximity_notes": [],
            "recommendations": [],
        }

    if not commits:
        return {
            "available": True,
            "repository": repository,
            "branch": branch,
            "reason": reason,
            "commit_count": 0,
            "correlated_commit_count": 0,
            "recent_commits": [],
            "relevant_changed_files": [],
            "time_proximity_summary": (
                "No recent GitHub commits were found within the configured "
                "incident lookback window."
            ),
            "time_proximity_notes": [],
            "recommendations": [],
        }

    correlated_commits = [
        commit for commit in commits
        if commit.get("correlation_proximity") in {"high", "medium"}
    ]
    prioritized_commits = correlated_commits if correlated_commits else commits

    file_summary_map: dict[str, dict] = {}
    recent_commits = []

    for commit in commits:
        short_sha = commit.get("short_sha") or str(commit.get("sha", ""))[:7]
        commit_files = commit.get("files") or []
        file_names = []

        for file_entry in commit_files:
            filename = file_entry.get("filename")
            if not filename:
                continue
            file_names.append(filename)

            if filename not in file_summary_map:
                file_summary_map[filename] = {
                    "filename": filename,
                    "status": file_entry.get("status", "unknown"),
                    "additions": int(file_entry.get("additions", 0) or 0),
                    "deletions": int(file_entry.get("deletions", 0) or 0),
                    "changes": int(file_entry.get("changes", 0) or 0),
                    "touch_count": 1,
                    "commits": [short_sha] if short_sha else [],
                }
            else:
                entry = file_summary_map[filename]
                entry["additions"] += int(file_entry.get("additions", 0) or 0)
                entry["deletions"] += int(file_entry.get("deletions", 0) or 0)
                entry["changes"] += int(file_entry.get("changes", 0) or 0)
                entry["touch_count"] += 1
                if short_sha and short_sha not in entry["commits"]:
                    entry["commits"].append(short_sha)

        recent_commits.append(
            {
                "sha": commit.get("sha", ""),
                "short_sha": short_sha,
                "message": commit.get("message", ""),
                "author": commit.get("author"),
                "committed_at": commit.get("committed_at"),
                "minutes_before_incident": commit.get("minutes_before_incident"),
                "correlation_proximity": commit.get("correlation_proximity", "unknown"),
                "html_url": commit.get("html_url"),
                "files_changed_count": int(commit.get("files_changed_count", len(commit_files)) or 0),
                "changed_files": file_names,
            }
        )

    time_proximity_notes = []
    for commit in prioritized_commits[:5]:
        short_sha = commit.get("short_sha") or str(commit.get("sha", ""))[:7]
        proximity = commit.get("correlation_proximity", "unknown")
        timing_desc = _format_commit_timing(commit.get("minutes_before_incident"))
        file_count = int(
            commit.get("files_changed_count", len(commit.get("files") or [])) or 0
        )
        time_proximity_notes.append(
            f"Commit {short_sha} occurred {timing_desc} ({proximity} time proximity) "
            f"and modified {file_count} file(s); timing alone does not confirm causality."
        )

    if correlated_commits:
        high_count = sum(
            1 for c in correlated_commits if c.get("correlation_proximity") == "high"
        )
        medium_count = sum(
            1 for c in correlated_commits if c.get("correlation_proximity") == "medium"
        )
        proximity_parts = []
        if high_count:
            proximity_parts.append(f"{high_count} high-proximity (<= 30m)")
        if medium_count:
            proximity_parts.append(f"{medium_count} medium-proximity (30m-120m)")
        proximity_label = " and ".join(proximity_parts)

        time_proximity_summary = (
            f"GitHub history shows {len(correlated_commits)} recent commit(s) "
            f"({proximity_label}) near the incident timestamp. "
            "These changes may be relevant context, though time proximity alone "
            "does not confirm that any commit caused the incident."
        )
    else:
        time_proximity_summary = (
            f"GitHub history shows {commit_count} commit(s) earlier in the "
            "lookback window with low time proximity (> 120 minutes before the "
            "incident); included as historical context without implying causality."
        )

    github_recommendations = []
    if correlated_commits:
        for commit in correlated_commits[:2]:
            short_sha = commit.get("short_sha") or str(commit.get("sha", ""))[:7]
            timing_desc = _format_commit_timing(commit.get("minutes_before_incident"))
            file_names = [
                f.get("filename")
                for f in (commit.get("files") or [])
                if f.get("filename")
            ]
            if file_names:
                displayed_files = ", ".join(file_names[:3])
                if len(file_names) > 3:
                    displayed_files += f" (+{len(file_names) - 3} more)"
                files_clause = f" touching {displayed_files}"
            else:
                files_clause = ""
            github_recommendations.append(
                f"Review commit {short_sha} ({timing_desc}){files_clause} "
                "to assess whether it contributed to the incident."
            )
    else:
        github_recommendations.append(
            "Review earlier repository commits in the lookback window only if "
            "logs or metrics implicate the modified files."
        )

    return {
        "available": True,
        "repository": repository,
        "branch": branch,
        "reason": reason,
        "commit_count": commit_count,
        "correlated_commit_count": correlated_count,
        "recent_commits": recent_commits,
        "relevant_changed_files": list(file_summary_map.values()),
        "time_proximity_summary": time_proximity_summary,
        "time_proximity_notes": time_proximity_notes,
        "recommendations": github_recommendations,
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

    github_changes = _collect_github_evidence(incident_time)
    github_correlation = summarize_github_correlation(github_changes)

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

    corroboration = f"{corroboration} {github_correlation['time_proximity_summary']}"

    for item in github_correlation["recommendations"]:
        if item not in recommendations:
            recommendations.append(item)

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
        "github_analysis": github_changes,
        "github_correlation": github_correlation,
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

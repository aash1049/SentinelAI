import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base, get_db
from app.main import app
from app.models.incident import Incident
from app.services import rca_engine


def make_incident(
    incident_id=1,
    created_at=None,
    title="API 500 Errors",
    severity="high",
    source="ml-anomaly-detector",
):
    return SimpleNamespace(
        id=incident_id,
        title=title,
        description="Simulated incident",
        severity=severity,
        status="open",
        source=source,
        created_at=created_at,
    )


def sample_metrics(
    *,
    request_rate=12.5,
    average_response_time=0.25,
    error_rate=0.4,
):
    return {
        "observed_at": "2026-11-30T12:00:00+00:00",
        "request_rate": request_rate,
        "average_response_time": average_response_time,
        "error_rate": error_rate,
        "endpoint_metrics": {
            "request_rates": [{"endpoint": "/simulate/error", "value": request_rate}],
            "average_response_times": [
                {"endpoint": "/simulate/error", "value": average_response_time}
            ],
        },
    }


def sample_logs(*, with_errors=True):
    if with_errors:
        matched_logs = [
            "2026-11-30 11:58:10,123 - ERROR - Simulated application error",
            "RuntimeError: Simulated demo service failure",
            "2026-11-30 11:58:10,125 - INFO - GET /simulate/error - Status: 500 - Duration: 0.0120 seconds",
        ]
        matched_event_count = 1
    else:
        matched_logs = []
        matched_event_count = 0

    return {
        "available": True,
        "matched_logs": matched_logs,
        "matched_event_count": matched_event_count,
        "historical_error_count": 0,
        "incident_window": {
            "start": "2026-11-30T11:55:00+00:00",
            "end": "2026-11-30T12:01:00+00:00",
        },
        "message": "Logs filtered using the incident timestamp.",
    }


def sample_github_changes(*, available=True, reason="ok", commits=None):
    commits = commits if commits is not None else []
    changed_files = []
    seen = {}
    correlated_count = 0

    for commit in commits:
        if commit.get("correlation_proximity") in {"high", "medium"}:
            correlated_count += 1
        for file_entry in commit.get("files", []):
            fname = file_entry["filename"]
            if fname not in seen:
                seen[fname] = {
                    "filename": fname,
                    "status": file_entry["status"],
                    "touch_count": 1,
                }
            else:
                seen[fname]["touch_count"] += 1
    changed_files = list(seen.values())

    return {
        "available": available,
        "enabled": available or reason != "disabled",
        "configured": available or reason not in {"disabled", "unconfigured"},
        "repository": "aash1049/SentinelAI",
        "branch": "main",
        "reason": reason,
        "message": (
            "GitHub commits retrieved and time-correlated against the incident timestamp."
            if available
            else f"GitHub unavailable: {reason}"
        ),
        "incident_window": {
            "start": "2026-11-29T12:00:00+00:00",
            "end": "2026-11-30T12:01:00+00:00",
            "lookback_hours": 24,
        },
        "limits": {"max_commits": 10, "max_files_per_commit": 25},
        "commits": commits,
        "commit_count": len(commits),
        "correlated_commit_count": correlated_count,
        "commits_truncated": False,
        "changed_files": changed_files,
    }


def test_generate_rca_includes_github_evidence_and_non_causal_proximity(monkeypatch):
    ist = timezone(timedelta(hours=5, minutes=30))
    incident_created_ist = datetime(2026, 11, 30, 17, 30, 0, tzinfo=ist)  # 12:00:00 UTC
    incident = make_incident(created_at=incident_created_ist)

    captured_calls = {}

    def fake_collect_metrics(at_time=None):
        return sample_metrics()

    def fake_collect_logs(incident_time=None, window_minutes=5, limit=5000):
        return sample_logs(with_errors=True)

    def fake_collect_github(incident_time=None):
        captured_calls["github_incident_time"] = incident_time
        return sample_github_changes(
            commits=[
                {
                    "sha": "abc1234567890def",
                    "short_sha": "abc1234",
                    "message": "Update demo endpoint handler",
                    "author": "aash1049",
                    "committed_at": "2026-11-30T11:48:00+00:00",
                    "minutes_before_incident": 12.0,
                    "correlation_proximity": "high",
                    "html_url": "https://github.com/aash1049/SentinelAI/commit/abc1234567890def",
                    "files": [
                        {
                            "filename": "sample-app/main.py",
                            "status": "modified",
                            "additions": 8,
                            "deletions": 2,
                            "changes": 10,
                        },
                        {
                            "filename": "backend/app/services/rca_engine.py",
                            "status": "modified",
                            "additions": 5,
                            "deletions": 1,
                            "changes": 6,
                        },
                    ],
                    "files_changed_count": 2,
                    "files_truncated": False,
                }
            ]
        )

    monkeypatch.setattr(rca_engine, "collect_metrics", fake_collect_metrics)
    monkeypatch.setattr(rca_engine, "collect_relevant_logs", fake_collect_logs)
    monkeypatch.setattr(rca_engine, "collect_github_changes", fake_collect_github)

    result = rca_engine.generate_rca(incident)

    # Passed normalized UTC incident created_at timestamp
    assert captured_calls["github_incident_time"] == datetime(
        2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc
    )

    # Existing Prometheus + log RCA logic stays intact
    assert result["confidence"] == "high"
    assert "/simulate/error" in result["likely_cause"]
    assert "RuntimeError" in result["likely_cause"]

    evidence = result["evidence"]
    assert evidence["affected_endpoints"] == ["/simulate/error"]
    assert evidence["exception_type"] == "RuntimeError"
    assert evidence["prometheus_metrics"]["error_rate"] == 0.4
    assert evidence["log_analysis"]["matched_event_count"] == 1

    # GitHub evidence and changed-file metadata included
    assert evidence["github_analysis"]["available"] is True
    assert evidence["github_analysis"]["commit_count"] == 1
    correlation = evidence["github_correlation"]
    assert correlation["available"] is True
    assert correlation["correlated_commit_count"] == 1
    assert correlation["recent_commits"][0]["short_sha"] == "abc1234"
    assert [f["filename"] for f in correlation["relevant_changed_files"]] == [
        "sample-app/main.py",
        "backend/app/services/rca_engine.py",
    ]
    assert correlation["relevant_changed_files"][0]["changes"] == 10

    # Explains time proximity without claiming commit definitely caused incident
    summary_lower = correlation["time_proximity_summary"].lower()
    assert "does not confirm" in summary_lower
    assert "definitely caused" not in summary_lower
    assert "high-proximity" in summary_lower
    assert "12.00 minutes before the incident" in correlation["time_proximity_notes"][0]
    assert "does not confirm causality" in correlation["time_proximity_notes"][0].lower()
    assert "high-proximity" in evidence["evidence_assessment"].lower()
    assert "does not confirm" in evidence["evidence_assessment"].lower()

    assert any(
        "Review commit abc1234" in rec and "sample-app/main.py" in rec
        for rec in result["recommendations"]
    )

    serialized = json.dumps(result)
    assert '"patch"' not in serialized


def test_generate_rca_handles_low_proximity_commits_without_claiming_causality(monkeypatch):
    incident_time = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)
    incident = make_incident(created_at=incident_time)

    monkeypatch.setattr(rca_engine, "collect_metrics", lambda at_time=None: sample_metrics(error_rate=0.0))
    monkeypatch.setattr(rca_engine, "collect_relevant_logs", lambda **kwargs: sample_logs(with_errors=False))
    monkeypatch.setattr(
        rca_engine,
        "collect_github_changes",
        lambda incident_time=None: sample_github_changes(
            commits=[
                {
                    "sha": "old1234567890",
                    "short_sha": "old1234",
                    "message": "Docs tweak",
                    "author": "aash1049",
                    "committed_at": "2026-11-30T06:00:00+00:00",
                    "minutes_before_incident": 360.0,
                    "correlation_proximity": "low",
                    "html_url": "https://github.com/aash1049/SentinelAI/commit/old1234567890",
                    "files": [
                        {
                            "filename": "README.md",
                            "status": "modified",
                            "additions": 3,
                            "deletions": 1,
                            "changes": 4,
                        }
                    ],
                    "files_changed_count": 1,
                    "files_truncated": False,
                }
            ]
        ),
    )

    result = rca_engine.generate_rca(incident)

    # Runtime evidence is inconclusive -> confidence remains low
    assert result["confidence"] == "low"
    correlation = result["evidence"]["github_correlation"]
    assert correlation["commit_count"] == 1
    assert correlation["correlated_commit_count"] == 0
    assert "low time proximity" in correlation["time_proximity_summary"].lower()
    assert "without implying causality" in correlation["time_proximity_summary"].lower()


@pytest.mark.parametrize(
    "github_payload",
    [
        sample_github_changes(available=False, reason="disabled"),
        sample_github_changes(available=False, reason="unconfigured"),
        sample_github_changes(available=False, reason="rate_limit_exceeded"),
        sample_github_changes(available=False, reason="authentication_failed"),
        sample_github_changes(available=False, reason="timeout"),
    ],
)
def test_generate_rca_degrades_gracefully_when_github_unavailable(monkeypatch, github_payload):
    incident = make_incident(created_at=datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc))

    monkeypatch.setattr(rca_engine, "collect_metrics", lambda at_time=None: sample_metrics())
    monkeypatch.setattr(rca_engine, "collect_relevant_logs", lambda **kwargs: sample_logs(with_errors=True))
    monkeypatch.setattr(rca_engine, "collect_github_changes", lambda incident_time=None: github_payload)

    result = rca_engine.generate_rca(incident)

    assert result["confidence"] == "high"
    assert "/simulate/error" in result["likely_cause"]
    assert result["evidence"]["github_analysis"]["available"] is False
    assert result["evidence"]["github_correlation"]["available"] is False
    assert "unavailable" in result["evidence"]["github_correlation"]["time_proximity_summary"].lower()
    json.dumps(result)


def test_generate_rca_handles_unexpected_github_exception(monkeypatch):
    incident = make_incident(created_at=datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc))

    monkeypatch.setattr(rca_engine, "collect_metrics", lambda at_time=None: sample_metrics())
    monkeypatch.setattr(rca_engine, "collect_relevant_logs", lambda **kwargs: sample_logs(with_errors=True))

    def boom(incident_time=None):
        raise RuntimeError("secret_token_should_never_surface")

    monkeypatch.setattr(rca_engine, "collect_github_changes", boom)

    result = rca_engine.generate_rca(incident)

    assert result["confidence"] == "high"
    assert result["evidence"]["github_analysis"]["available"] is False
    assert result["evidence"]["github_analysis"]["reason"] == "unexpected_error"
    assert "secret_token_should_never_surface" not in json.dumps(result)


def test_rca_endpoints_persist_and_return_github_evidence(monkeypatch, tmp_path):
    db_file = tmp_path / "test_rca.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)

    with TestingSessionLocal() as seed_db:
        incident = Incident(
            title="Checkout 500 spike",
            description="Errors after recent deploy",
            severity="high",
            status="open",
            source="sentinelai",
            created_at=datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc),
        )
        seed_db.add(incident)
        seed_db.commit()
        seed_db.refresh(incident)
        incident_id = incident.id

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr(rca_engine, "collect_metrics", lambda at_time=None: sample_metrics())
    monkeypatch.setattr(rca_engine, "collect_relevant_logs", lambda **kwargs: sample_logs(with_errors=True))
    monkeypatch.setattr(
        rca_engine,
        "collect_github_changes",
        lambda incident_time=None: sample_github_changes(
            commits=[
                {
                    "sha": "1234567890abcdef",
                    "short_sha": "1234567",
                    "message": "Deploy config change",
                    "author": "aash1049",
                    "committed_at": "2026-11-30T11:55:00+00:00",
                    "minutes_before_incident": 5.0,
                    "correlation_proximity": "high",
                    "html_url": "https://github.com/aash1049/SentinelAI/commit/1234567890abcdef",
                    "files": [
                        {
                            "filename": "sample-app/main.py",
                            "status": "modified",
                            "additions": 3,
                            "deletions": 1,
                            "changes": 4,
                        }
                    ],
                    "files_changed_count": 1,
                    "files_truncated": False,
                }
            ]
        ),
    )

    app.dependency_overrides[get_db] = override_get_db

    async def run_requests():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            post_resp = await client.post(f"/api/v1/incidents/{incident_id}/rca")
            get_resp = await client.get(f"/api/v1/incidents/{incident_id}/rca")
            return post_resp, get_resp

    try:
        post_response, get_response = asyncio.run(run_requests())
    finally:
        app.dependency_overrides.clear()
        engine.dispose()

    assert post_response.status_code == 200
    created_report = post_response.json()["report"]
    assert created_report["evidence"]["github_analysis"]["commit_count"] == 1
    assert created_report["evidence"]["github_correlation"]["correlated_commit_count"] == 1
    assert created_report["evidence"]["github_correlation"]["relevant_changed_files"][0]["filename"] == "sample-app/main.py"

    assert get_response.status_code == 200
    fetched_report = get_response.json()
    assert fetched_report["id"] == created_report["id"]
    assert fetched_report["evidence"]["github_analysis"]["commits"][0]["short_sha"] == "1234567"
    assert fetched_report["evidence"]["prometheus_metrics"]["error_rate"] == 0.4

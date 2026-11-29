import json
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import requests
from github import (
    BadCredentialsException,
    GithubException,
    RateLimitExceededException,
    UnknownObjectException,
)

from app.core.config import Settings
from app.services import github_service
from app.services.github_service import collect_github_changes, normalize_datetime


BASE_DB_ENV = {
    "POSTGRES_USER": "test_user",
    "POSTGRES_PASSWORD": "test_password",
    "POSTGRES_DB": "test_db",
}


def make_settings(**overrides) -> Settings:
    params = {
        **BASE_DB_ENV,
        "_env_file": None,
        "GITHUB_ENABLED": True,
        "GITHUB_TOKEN": "ghp_super_secret_test_token_999",
        "GITHUB_REPO": "aash1049/SentinelAI",
        "GITHUB_BRANCH": "main",
        "GITHUB_LOOKBACK_HOURS": 24,
        "GITHUB_MAX_COMMITS": 10,
        "GITHUB_MAX_FILES_PER_COMMIT": 25,
        "GITHUB_TIMEOUT_SECONDS": 5,
        **overrides,
    }
    return Settings(**params)


class GuardedFakeFile:
    """Fake PyGithub file object that forbids reading raw diffs/patches."""

    def __init__(self, filename, status="modified", additions=1, deletions=0, changes=1):
        self.filename = filename
        self.status = status
        self.additions = additions
        self.deletions = deletions
        self.changes = changes

    @property
    def patch(self):
        raise AssertionError("Raw patch/diff access is forbidden.")


class GuardedCommit:
    """Fake PyGithub commit object that tracks whether `.files` is accessed."""

    def __init__(
        self,
        sha,
        message,
        committed_at,
        author_login="aash1049",
        files=None,
        html_url=None,
        forbid_files_access=False,
    ):
        self.sha = sha
        self.html_url = html_url or f"https://github.com/aash1049/SentinelAI/commit/{sha}"
        self.author = SimpleNamespace(login=author_login) if author_login else None
        self.commit = SimpleNamespace(
            message=message,
            committer=SimpleNamespace(date=committed_at, name=author_login or "Committer"),
            author=SimpleNamespace(date=committed_at, name=author_login or "Author"),
        )
        self._files = files or []
        self._forbid_files_access = forbid_files_access
        self.files_accessed = False

    @property
    def files(self):
        if self._forbid_files_access:
            raise AssertionError(".files should not be accessed for commits past GITHUB_MAX_COMMITS")
        self.files_accessed = True
        return self._files


def test_disabled_integration_makes_no_network_calls(monkeypatch):
    github_ctor = MagicMock()
    monkeypatch.setattr(github_service, "Github", github_ctor)

    cfg = make_settings(GITHUB_ENABLED=False)
    result = collect_github_changes(
        incident_time=datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc),
        config=cfg,
    )

    github_ctor.assert_not_called()
    assert result["available"] is False
    assert result["enabled"] is False
    assert result["reason"] == "disabled"
    assert result["commits"] == []
    json.dumps(result)


@pytest.mark.parametrize(
    "overrides",
    [
        {"GITHUB_REPO": None},
        {"GITHUB_TOKEN": None},
    ],
)
def test_missing_config_makes_no_network_calls(monkeypatch, overrides):
    github_ctor = MagicMock()
    monkeypatch.setattr(github_service, "Github", github_ctor)

    cfg = make_settings(**overrides)
    result = collect_github_changes(
        incident_time=datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc),
        config=cfg,
    )

    github_ctor.assert_not_called()
    assert result["available"] is False
    assert result["configured"] is False
    assert result["reason"] == "unconfigured"
    json.dumps(result)


def test_missing_incident_time_makes_no_network_calls(monkeypatch):
    github_ctor = MagicMock()
    monkeypatch.setattr(github_service, "Github", github_ctor)

    cfg = make_settings()
    result = collect_github_changes(incident_time=None, config=cfg)

    github_ctor.assert_not_called()
    assert result["available"] is False
    assert result["reason"] == "missing_incident_time"
    json.dumps(result)


def test_collect_commits_with_utc_normalization_and_correlation(monkeypatch):
    ist = timezone(timedelta(hours=5, minutes=30))
    incident_time_ist = datetime(2026, 11, 29, 17, 30, 0, tzinfo=ist)  # 12:00:00 UTC

    # Naive UTC timestamp 10 minutes before incident
    commit_recent = GuardedCommit(
        sha="abc1234567890def",
        message="Fix checkout exception handling\n\nDetailed body omitted",
        committed_at=datetime(2026, 11, 29, 11, 50, 0),
        files=[
            GuardedFakeFile("sample-app/main.py", status="modified", additions=10, deletions=2, changes=12),
            GuardedFakeFile("backend/app/api/rca.py", status="modified", additions=4, deletions=1, changes=5),
        ],
    )
    # Non-UTC timestamp 90 minutes before incident -> medium proximity
    commit_medium = GuardedCommit(
        sha="def9876543210abc",
        message="Refactor metrics helper",
        committed_at=datetime(2026, 11, 29, 16, 0, 0, tzinfo=ist),  # 10:30:00 UTC
        files=[GuardedFakeFile("sample-app/main.py", status="modified", additions=2, deletions=1, changes=3)],
    )
    # 5 hours before incident -> low proximity
    commit_old = GuardedCommit(
        sha="1112223334445556",
        message="Update README documentation",
        committed_at=datetime(2026, 11, 29, 7, 0, 0, tzinfo=timezone.utc),
        files=[GuardedFakeFile("README.md", status="modified", additions=5, deletions=0, changes=5)],
    )
    # Out-of-window commit (older than 24h) -> filtered out defensively
    commit_outside = GuardedCommit(
        sha="9998887776665554",
        message="Old unrelated commit",
        committed_at=datetime(2026, 11, 27, 10, 0, 0, tzinfo=timezone.utc),
        forbid_files_access=True,
    )

    mock_repo = MagicMock()
    mock_repo.get_commits.return_value = [
        commit_recent,
        commit_medium,
        commit_old,
        commit_outside,
    ]
    mock_client = MagicMock()
    mock_client.get_repo.return_value = mock_repo

    captured_auth = {}

    def fake_github_ctor(**kwargs):
        captured_auth.update(kwargs)
        return mock_client

    monkeypatch.setattr(github_service, "Github", fake_github_ctor)

    cfg = make_settings()
    result = collect_github_changes(incident_time=incident_time_ist, config=cfg)

    assert captured_auth["timeout"] == 5
    assert captured_auth["retry"] == 0
    assert captured_auth["auth"].token == "ghp_super_secret_test_token_999"

    mock_client.get_repo.assert_called_once_with("aash1049/SentinelAI")
    mock_repo.get_commits.assert_called_once_with(
        since=datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc),
        until=datetime(2026, 11, 29, 12, 1, 0, tzinfo=timezone.utc),
        sha="main",
    )
    mock_client.close.assert_called_once()

    assert result["available"] is True
    assert result["reason"] == "ok"
    assert result["commit_count"] == 3
    assert result["correlated_commit_count"] == 2
    assert result["commits_truncated"] is False

    first = result["commits"][0]
    assert first["short_sha"] == "abc1234"
    assert first["message"] == "Fix checkout exception handling"
    assert first["committed_at"] == "2026-11-29T11:50:00+00:00"
    assert first["minutes_before_incident"] == 10.0
    assert first["correlation_proximity"] == "high"
    assert len(first["files"]) == 2
    assert "patch" not in first["files"][0]

    assert result["commits"][1]["correlation_proximity"] == "medium"
    assert result["commits"][2]["correlation_proximity"] == "low"

    changed = {item["filename"]: item for item in result["changed_files"]}
    assert changed["sample-app/main.py"]["touch_count"] == 2
    assert set(changed.keys()) == {"sample-app/main.py", "backend/app/api/rca.py", "README.md"}

    # Ensure strictly JSON-serializable output
    serialized = json.dumps(result)
    assert "ghp_super_secret_test_token_999" not in serialized


def test_branch_omitted_from_get_commits_when_none(monkeypatch):
    mock_repo = MagicMock()
    mock_repo.get_commits.return_value = []
    mock_client = MagicMock()
    mock_client.get_repo.return_value = mock_repo
    monkeypatch.setattr(github_service, "Github", lambda **kwargs: mock_client)

    cfg = make_settings(GITHUB_BRANCH=None)
    result = collect_github_changes(
        incident_time=datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc),
        config=cfg,
    )

    call_kwargs = mock_repo.get_commits.call_args.kwargs
    assert "sha" not in call_kwargs
    assert result["available"] is True
    assert result["commit_count"] == 0


def test_enforces_max_commits_and_max_files_per_commit(monkeypatch):
    incident_time = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)

    many_files = [GuardedFakeFile(f"src/file_{i}.py") for i in range(6)]
    commit_1 = GuardedCommit(
        sha="aaaa1111bbbb2222",
        message="A" * 250,
        committed_at=incident_time - timedelta(minutes=5),
        files=many_files,
        html_url="https://evil.example.com/spoofed",
    )
    commit_2 = GuardedCommit(
        sha="cccc3333dddd4444",
        message="Second commit",
        committed_at=incident_time - timedelta(minutes=15),
        files=[GuardedFakeFile("src/other.py")],
    )
    commit_3_over_limit = GuardedCommit(
        sha="eeee5555ffff6666",
        message="Should not load files",
        committed_at=incident_time - timedelta(minutes=20),
        forbid_files_access=True,
    )

    mock_repo = MagicMock()
    mock_repo.get_commits.return_value = [commit_1, commit_2, commit_3_over_limit]
    mock_client = MagicMock()
    mock_client.get_repo.return_value = mock_repo
    monkeypatch.setattr(github_service, "Github", lambda **kwargs: mock_client)

    cfg = make_settings(GITHUB_MAX_COMMITS=2, GITHUB_MAX_FILES_PER_COMMIT=3)
    result = collect_github_changes(incident_time=incident_time, config=cfg)

    assert result["commit_count"] == 2
    assert result["commits_truncated"] is True
    assert commit_1.files_accessed is True
    assert commit_2.files_accessed is True

    first = result["commits"][0]
    assert len(first["files"]) == 3
    assert first["files_changed_count"] == 6
    assert first["files_truncated"] is True
    assert len(first["message"]) == 200
    assert first["message"].endswith("...")
    assert first["html_url"] is None
    json.dumps(result)


@pytest.mark.parametrize(
    ("exc", "expected_reason"),
    [
        (BadCredentialsException(401, {"message": "Bad credentials"}, {}), "authentication_failed"),
        (RateLimitExceededException(403, {"message": "API rate limit exceeded"}, {}), "rate_limit_exceeded"),
        (UnknownObjectException(404, {"message": "Not Found"}, {}), "repository_or_branch_not_found"),
        (GithubException(401, {"message": "Unauthorized"}, {}), "authentication_failed"),
        (GithubException(403, {"message": "Forbidden"}, {}), "rate_limit_or_forbidden"),
        (GithubException(502, {"message": "Bad Gateway"}, {}), "github_api_error"),
        (requests.Timeout("timed out"), "timeout"),
        (requests.ConnectionError("connection refused"), "network_error"),
    ],
)
def test_graceful_error_handling_and_no_secret_leak(monkeypatch, caplog, exc, expected_reason):
    secret_token = "ghp_never_leak_this_secret_token_777"
    mock_client = MagicMock()
    mock_client.get_repo.side_effect = exc
    monkeypatch.setattr(github_service, "Github", lambda **kwargs: mock_client)

    cfg = make_settings(GITHUB_TOKEN=secret_token)

    with caplog.at_level(logging.WARNING, logger="sentinelai"):
        result = collect_github_changes(
            incident_time=datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc),
            config=cfg,
        )

    mock_client.close.assert_called_once()
    assert result["available"] is False
    assert result["reason"] == expected_reason
    assert result["commits"] == []

    serialized = json.dumps(result)
    assert secret_token not in serialized
    assert secret_token not in caplog.text


def test_normalize_datetime_handles_none_naive_and_offset_datetimes():
    assert normalize_datetime(None) is None

    naive = datetime(2026, 11, 29, 10, 0, 0)
    assert normalize_datetime(naive) == datetime(2026, 11, 29, 10, 0, 0, tzinfo=timezone.utc)

    plus_two = timezone(timedelta(hours=2))
    aware = datetime(2026, 11, 29, 12, 0, 0, tzinfo=plus_two)
    assert normalize_datetime(aware) == datetime(2026, 11, 29, 10, 0, 0, tzinfo=timezone.utc)

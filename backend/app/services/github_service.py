import logging
from datetime import datetime, timedelta, timezone

import requests
from github import (
    Auth,
    BadCredentialsException,
    Github,
    GithubException,
    RateLimitExceededException,
    UnknownObjectException,
)

from app.core.config import Settings, settings


logger = logging.getLogger("sentinelai")

POST_INCIDENT_BUFFER_MINUTES = 1
MAX_COMMIT_MESSAGE_LENGTH = 200
MAX_AGGREGATED_FILES = 100
HIGH_PROXIMITY_MINUTES = 30.0
MEDIUM_PROXIMITY_MINUTES = 120.0


def normalize_datetime(value: datetime | None) -> datetime | None:
    """Convert a datetime into timezone-aware UTC."""
    if value is None:
        return None

    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)

    return value.astimezone(timezone.utc)


def _truncate_message(message: str | None) -> str:
    """Extract a single-line, length-bounded commit summary."""
    if not message:
        return ""

    first_line = " ".join(message.splitlines()[0].split())
    if len(first_line) <= MAX_COMMIT_MESSAGE_LENGTH:
        return first_line

    return first_line[: MAX_COMMIT_MESSAGE_LENGTH - 3].rstrip() + "..."


def _classify_proximity(minutes_before_incident: float) -> str:
    """Classify how closely a commit preceded the incident timestamp."""
    if -POST_INCIDENT_BUFFER_MINUTES <= minutes_before_incident <= HIGH_PROXIMITY_MINUTES:
        return "high"
    if HIGH_PROXIMITY_MINUTES < minutes_before_incident <= MEDIUM_PROXIMITY_MINUTES:
        return "medium"
    return "low"


def _extract_commit_timestamp(commit) -> datetime | None:
    """Extract and UTC-normalize the commit timestamp."""
    git_commit = getattr(commit, "commit", None)
    if git_commit is None:
        return None

    for actor_attr in ("committer", "author"):
        actor = getattr(git_commit, actor_attr, None)
        actor_date = getattr(actor, "date", None) if actor is not None else None
        if isinstance(actor_date, datetime):
            return normalize_datetime(actor_date)

    return None


def _extract_commit_author(commit) -> str | None:
    """Extract a safe author identifier from commit metadata."""
    github_author = getattr(commit, "author", None)
    login = getattr(github_author, "login", None) if github_author is not None else None
    if isinstance(login, str) and login.strip():
        return login.strip()

    git_commit = getattr(commit, "commit", None)
    git_author = getattr(git_commit, "author", None) if git_commit is not None else None
    name = getattr(git_author, "name", None) if git_author is not None else None
    if isinstance(name, str) and name.strip():
        return name.strip()

    return None


def _extract_changed_files(commit, max_files: int) -> tuple[list[dict], int, bool]:
    """Extract bounded changed-file metadata without fetching patches or diffs."""
    raw_files = getattr(commit, "files", None) or []
    total_files = len(raw_files)
    truncated = total_files > max_files

    extracted = []
    for file_obj in raw_files[:max_files]:
        filename = getattr(file_obj, "filename", None)
        if not isinstance(filename, str) or not filename:
            continue

        extracted.append(
            {
                "filename": filename,
                "status": str(getattr(file_obj, "status", "unknown") or "unknown"),
                "additions": int(getattr(file_obj, "additions", 0) or 0),
                "deletions": int(getattr(file_obj, "deletions", 0) or 0),
                "changes": int(getattr(file_obj, "changes", 0) or 0),
            }
        )

    return extracted, total_files, truncated


def _safe_commit_url(commit) -> str | None:
    """Return commit html_url only if it uses an expected GitHub HTTPS URL."""
    url = getattr(commit, "html_url", None)
    if isinstance(url, str) and url.startswith("https://github.com/"):
        return url
    return None


def _build_unavailable_result(
    cfg: Settings,
    *,
    reason: str,
    message: str,
    window: dict | None = None,
) -> dict:
    """Construct a consistent JSON-serializable fallback response."""
    return {
        "available": False,
        "enabled": bool(cfg.GITHUB_ENABLED),
        "configured": bool(cfg.github_configured),
        "repository": cfg.GITHUB_REPO,
        "branch": cfg.GITHUB_BRANCH,
        "reason": reason,
        "message": message,
        "incident_window": window,
        "limits": {
            "max_commits": cfg.GITHUB_MAX_COMMITS,
            "max_files_per_commit": cfg.GITHUB_MAX_FILES_PER_COMMIT,
        },
        "commits": [],
        "commit_count": 0,
        "correlated_commit_count": 0,
        "commits_truncated": False,
        "changed_files": [],
    }


def _create_readonly_client(cfg: Settings) -> Github:
    """Instantiate a read-only PyGithub client using the configured SecretStr token."""
    if cfg.GITHUB_TOKEN is None:
        raise ValueError("GitHub token is not configured.")

    token_value = cfg.GITHUB_TOKEN.get_secret_value()
    return Github(
        auth=Auth.Token(token_value),
        timeout=cfg.GITHUB_TIMEOUT_SECONDS,
        per_page=min(cfg.GITHUB_MAX_COMMITS, 100),
        retry=0,
    )


def collect_github_changes(
    incident_time: datetime | None = None,
    config: Settings | None = None,
) -> dict:
    """Retrieve recent commits and changed-file metadata around an incident timestamp.

    Read-only: connects only to the configured repository/branch, never accesses
    patches or diffs, and never executes repository modifications or shell commands.
    """
    cfg = config or settings

    if not cfg.GITHUB_ENABLED:
        return _build_unavailable_result(
            cfg,
            reason="disabled",
            message="GitHub integration is disabled.",
        )

    if not cfg.github_configured or cfg.GITHUB_REPO is None:
        return _build_unavailable_result(
            cfg,
            reason="unconfigured",
            message="GitHub repository or token is not configured.",
        )

    normalized_incident_time = normalize_datetime(incident_time)
    if normalized_incident_time is None:
        return _build_unavailable_result(
            cfg,
            reason="missing_incident_time",
            message="Incident timestamp is unavailable. Commits could not be time-correlated.",
        )

    window_start = normalized_incident_time - timedelta(hours=cfg.GITHUB_LOOKBACK_HOURS)
    window_end = normalized_incident_time + timedelta(minutes=POST_INCIDENT_BUFFER_MINUTES)
    window_info = {
        "start": window_start.isoformat(),
        "end": window_end.isoformat(),
        "lookback_hours": cfg.GITHUB_LOOKBACK_HOURS,
    }

    client: Github | None = None
    try:
        client = _create_readonly_client(cfg)
        repo = client.get_repo(cfg.GITHUB_REPO)

        commit_query = {
            "since": window_start,
            "until": window_end,
        }
        if cfg.GITHUB_BRANCH is not None:
            commit_query["sha"] = cfg.GITHUB_BRANCH

        paginated_commits = repo.get_commits(**commit_query)

        commits_data = []
        commits_truncated = False
        aggregated_files: dict[str, dict] = {}
        correlated_count = 0

        for commit in paginated_commits:
            commit_time = _extract_commit_timestamp(commit)
            if commit_time is not None and not (window_start <= commit_time <= window_end):
                continue

            if len(commits_data) >= cfg.GITHUB_MAX_COMMITS:
                commits_truncated = True
                break

            files, total_files, files_truncated = _extract_changed_files(
                commit,
                cfg.GITHUB_MAX_FILES_PER_COMMIT,
            )

            if commit_time is not None:
                minutes_before = round(
                    (normalized_incident_time - commit_time).total_seconds() / 60.0,
                    2,
                )
                proximity = _classify_proximity(minutes_before)
                committed_at = commit_time.isoformat()
            else:
                minutes_before = None
                proximity = "unknown"
                committed_at = None

            if proximity in {"high", "medium"}:
                correlated_count += 1

            raw_sha = str(getattr(commit, "sha", "") or "")
            raw_message = getattr(getattr(commit, "commit", None), "message", None)

            commits_data.append(
                {
                    "sha": raw_sha,
                    "short_sha": raw_sha[:7],
                    "message": _truncate_message(raw_message),
                    "author": _extract_commit_author(commit),
                    "committed_at": committed_at,
                    "minutes_before_incident": minutes_before,
                    "correlation_proximity": proximity,
                    "html_url": _safe_commit_url(commit),
                    "files": files,
                    "files_changed_count": total_files,
                    "files_truncated": files_truncated,
                }
            )

            for file_entry in files:
                if len(aggregated_files) >= MAX_AGGREGATED_FILES:
                    break
                fname = file_entry["filename"]
                if fname not in aggregated_files:
                    aggregated_files[fname] = {
                        "filename": fname,
                        "status": file_entry["status"],
                        "touch_count": 1,
                    }
                else:
                    aggregated_files[fname]["touch_count"] += 1

        return {
            "available": True,
            "enabled": True,
            "configured": True,
            "repository": cfg.GITHUB_REPO,
            "branch": cfg.GITHUB_BRANCH,
            "reason": "ok",
            "message": (
                "GitHub commits retrieved and time-correlated against the incident timestamp."
                if commits_data
                else "No commits were found within the configured incident window."
            ),
            "incident_window": window_info,
            "limits": {
                "max_commits": cfg.GITHUB_MAX_COMMITS,
                "max_files_per_commit": cfg.GITHUB_MAX_FILES_PER_COMMIT,
            },
            "commits": commits_data,
            "commit_count": len(commits_data),
            "correlated_commit_count": correlated_count,
            "commits_truncated": commits_truncated,
            "changed_files": list(aggregated_files.values()),
        }

    except BadCredentialsException:
        logger.warning(
            "GitHub authentication failed while querying repository %s",
            cfg.GITHUB_REPO,
        )
        return _build_unavailable_result(
            cfg,
            reason="authentication_failed",
            message="GitHub authentication failed.",
            window=window_info,
        )

    except RateLimitExceededException:
        logger.warning(
            "GitHub API rate limit exceeded while querying repository %s",
            cfg.GITHUB_REPO,
        )
        return _build_unavailable_result(
            cfg,
            reason="rate_limit_exceeded",
            message="GitHub API rate limit exceeded.",
            window=window_info,
        )

    except UnknownObjectException:
        logger.warning(
            "Configured GitHub repository or branch was not found: %s",
            cfg.GITHUB_REPO,
        )
        return _build_unavailable_result(
            cfg,
            reason="repository_or_branch_not_found",
            message="Configured GitHub repository or branch was not found.",
            window=window_info,
        )

    except GithubException as error:
        status_code = getattr(error, "status", None)
        logger.warning(
            "GitHub API returned status %s for repository %s",
            status_code,
            cfg.GITHUB_REPO,
        )
        if status_code == 401:
            reason = "authentication_failed"
            message = "GitHub authentication failed."
        elif status_code in {403, 429}:
            reason = "rate_limit_or_forbidden"
            message = "GitHub API access forbidden or rate-limited."
        else:
            reason = "github_api_error"
            message = "GitHub API request failed."

        return _build_unavailable_result(
            cfg,
            reason=reason,
            message=message,
            window=window_info,
        )

    except (requests.Timeout, TimeoutError):
        logger.warning(
            "GitHub API request timed out for repository %s",
            cfg.GITHUB_REPO,
        )
        return _build_unavailable_result(
            cfg,
            reason="timeout",
            message="GitHub API request timed out.",
            window=window_info,
        )

    except requests.RequestException:
        logger.warning(
            "Network error occurred while querying GitHub repository %s",
            cfg.GITHUB_REPO,
        )
        return _build_unavailable_result(
            cfg,
            reason="network_error",
            message="Network error occurred while contacting GitHub.",
            window=window_info,
        )

    finally:
        if client is not None and hasattr(client, "close"):
            try:
                client.close()
            except Exception:
                pass

from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import ROOT_ENV_FILE, Settings


BASE_DB_ENV = {
    "POSTGRES_USER": "test_user",
    "POSTGRES_PASSWORD": "test_password",
    "POSTGRES_DB": "test_db",
}

ALL_MANAGED_ENV_KEYS = [
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "POSTGRES_DB",
    "POSTGRES_HOST",
    "POSTGRES_PORT",
    "REDIS_URL",
    "GITHUB_ENABLED",
    "GITHUB_TOKEN",
    "GITHUB_REPO",
    "GITHUB_BRANCH",
    "GITHUB_LOOKBACK_HOURS",
    "GITHUB_MAX_COMMITS",
    "GITHUB_MAX_FILES_PER_COMMIT",
    "GITHUB_TIMEOUT_SECONDS",
]


@pytest.fixture
def clean_env(monkeypatch):
    for key in ALL_MANAGED_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def build_settings(**overrides) -> Settings:
    params = {**BASE_DB_ENV, "_env_file": None, **overrides}
    return Settings(**params)


def test_existing_postgres_and_redis_settings_remain_compatible(clean_env):
    cfg = build_settings(
        POSTGRES_HOST="db.internal",
        POSTGRES_PORT=5432,
        REDIS_URL="redis://redis.internal:6379/1",
    )

    assert cfg.POSTGRES_USER == "test_user"
    assert cfg.POSTGRES_PASSWORD == "test_password"
    assert cfg.POSTGRES_DB == "test_db"
    assert cfg.POSTGRES_HOST == "db.internal"
    assert cfg.POSTGRES_PORT == 5432
    assert cfg.REDIS_URL == "redis://redis.internal:6379/1"
    assert (
        cfg.database_url
        == "postgresql+psycopg://test_user:test_password@db.internal:5432/test_db"
    )


def test_existing_postgres_and_redis_defaults(clean_env):
    cfg = build_settings()

    assert cfg.POSTGRES_HOST == "localhost"
    assert cfg.POSTGRES_PORT == 5433
    assert cfg.REDIS_URL == "redis://localhost:6379/0"
    assert (
        cfg.database_url
        == "postgresql+psycopg://test_user:test_password@localhost:5433/test_db"
    )


def test_github_integration_defaults_to_disabled(clean_env):
    cfg = build_settings()

    assert cfg.GITHUB_ENABLED is False
    assert cfg.GITHUB_TOKEN is None
    assert cfg.GITHUB_REPO is None
    assert cfg.GITHUB_BRANCH is None
    assert cfg.GITHUB_LOOKBACK_HOURS == 24
    assert cfg.GITHUB_MAX_COMMITS == 10
    assert cfg.GITHUB_MAX_FILES_PER_COMMIT == 25
    assert cfg.GITHUB_TIMEOUT_SECONDS == 5
    assert cfg.github_configured is False


@pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
def test_blank_github_values_normalize_to_none(clean_env, blank):
    cfg = build_settings(
        GITHUB_TOKEN=blank,
        GITHUB_REPO=blank,
        GITHUB_BRANCH=blank,
    )

    assert cfg.GITHUB_TOKEN is None
    assert cfg.GITHUB_REPO is None
    assert cfg.GITHUB_BRANCH is None
    assert cfg.github_configured is False


@pytest.mark.parametrize(
    "repo",
    [
        "aash1049/SentinelAI",
        "  org-name/repo.name_1  ",
        "my_org/my-service.v2",
    ],
)
def test_valid_github_repo_values_are_accepted(clean_env, repo):
    cfg = build_settings(
        GITHUB_ENABLED=True,
        GITHUB_TOKEN="ghp_test_token_value",
        GITHUB_REPO=repo,
    )

    assert cfg.GITHUB_REPO == repo.strip()
    assert cfg.github_configured is True


@pytest.mark.parametrize(
    "branch",
    [
        "main",
        "  develop  ",
        "release/v1.2.0",
        "feature/github_rca-stage1",
        "hotfix/2026.11/patch-1",
    ],
)
def test_valid_github_branch_values_are_accepted(clean_env, branch):
    cfg = build_settings(GITHUB_BRANCH=branch)

    assert cfg.GITHUB_BRANCH == branch.strip()


@pytest.mark.parametrize(
    "invalid_repo",
    [
        "SentinelAI",
        "https://github.com/aash1049/SentinelAI",
        "git@github.com:aash1049/SentinelAI.git",
        "aash1049/SentinelAI/extra",
        "../SentinelAI",
        "aash1049/..",
        "./SentinelAI",
        "aash1049/.",
        "aash1049/SentinelAI?tab=readme",
        "aash 1049/SentinelAI",
    ],
)
def test_invalid_github_repo_values_are_rejected(clean_env, invalid_repo):
    with pytest.raises(ValidationError):
        build_settings(GITHUB_REPO=invalid_repo)


@pytest.mark.parametrize(
    "invalid_branch",
    [
        "main//dev",
        "feature//sub/branch",
        "feature.",
        "feature./sub",
        ".hidden",
        "feature/.hidden",
        "feature..branch",
        "feature.lock",
        "feature.lock/sub",
        "-flag",
        "/main",
        "main/",
        "feature~1",
        "feature^2",
        "feature:bar",
        "feature?bar",
        "feature*bar",
        "feature[0]",
        "feature\\bar",
        "feature@{1}",
        "feature branch",
        "feature\nbranch",
    ],
)
def test_invalid_github_branch_values_are_rejected(clean_env, invalid_branch):
    with pytest.raises(ValidationError):
        build_settings(GITHUB_BRANCH=invalid_branch)


def test_github_token_is_secret_str_and_not_exposed(clean_env):
    raw_secret = "github_pat_example_only_not_real_12345"
    cfg = build_settings(
        GITHUB_ENABLED=True,
        GITHUB_TOKEN=raw_secret,
        GITHUB_REPO="aash1049/SentinelAI",
    )

    assert isinstance(cfg.GITHUB_TOKEN, SecretStr)
    assert cfg.GITHUB_TOKEN.get_secret_value() == raw_secret
    assert raw_secret not in str(cfg.GITHUB_TOKEN)
    assert raw_secret not in repr(cfg.GITHUB_TOKEN)
    assert raw_secret not in str(cfg)
    assert raw_secret not in repr(cfg)


@pytest.mark.parametrize(
    ("field_name", "valid_min", "valid_max", "too_low", "too_high"),
    [
        ("GITHUB_LOOKBACK_HOURS", 1, 168, 0, 169),
        ("GITHUB_MAX_COMMITS", 1, 50, 0, 51),
        ("GITHUB_MAX_FILES_PER_COMMIT", 1, 100, 0, 101),
        ("GITHUB_TIMEOUT_SECONDS", 1, 30, 0, 31),
    ],
)
def test_numeric_configuration_limits_are_enforced(
    clean_env,
    field_name,
    valid_min,
    valid_max,
    too_low,
    too_high,
):
    assert getattr(build_settings(**{field_name: valid_min}), field_name) == valid_min
    assert getattr(build_settings(**{field_name: valid_max}), field_name) == valid_max

    with pytest.raises(ValidationError):
        build_settings(**{field_name: too_low})

    with pytest.raises(ValidationError):
        build_settings(**{field_name: too_high})


def test_root_env_path_is_independent_of_working_directory(clean_env, monkeypatch, tmp_path):
    expected_root_env = Path(__file__).resolve().parents[2] / ".env"

    assert ROOT_ENV_FILE.is_absolute()
    assert ROOT_ENV_FILE == expected_root_env
    assert Settings.model_config["env_file"] == expected_root_env

    # Simulate running from an unrelated working directory.
    unrelated_cwd = tmp_path / "nested" / "cwd"
    unrelated_cwd.mkdir(parents=True)
    monkeypatch.chdir(unrelated_cwd)

    assert ROOT_ENV_FILE == expected_root_env
    assert Settings.model_config["env_file"] == expected_root_env

    # Verify loading an explicit env file also works from any working directory.
    temp_env = tmp_path / ".env"
    temp_env.write_text(
        "\n".join(
            [
                "POSTGRES_USER=cwd_user",
                "POSTGRES_PASSWORD=cwd_pass",
                "POSTGRES_DB=cwd_db",
                "GITHUB_ENABLED=true",
                "GITHUB_TOKEN=ghp_cwd_test_secret",
                "GITHUB_REPO=aash1049/SentinelAI",
                "GITHUB_BRANCH=main",
            ]
        ),
        encoding="utf-8",
    )

    cfg = Settings(_env_file=temp_env)
    assert cfg.POSTGRES_USER == "cwd_user"
    assert cfg.GITHUB_ENABLED is True
    assert cfg.GITHUB_REPO == "aash1049/SentinelAI"
    assert cfg.GITHUB_BRANCH == "main"
    assert cfg.github_configured is True

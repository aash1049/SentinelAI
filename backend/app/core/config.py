import re
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


ROOT_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"

GITHUB_REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
GITHUB_BRANCH_PATTERN = re.compile(r"^[A-Za-z0-9_./-]+$")


class Settings(BaseSettings):
    POSTGRES_USER: str
    POSTGRES_PASSWORD: str
    POSTGRES_DB: str
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5433

    REDIS_URL: str = "redis://localhost:6379/0"

    # Read-only GitHub integration configuration
    GITHUB_ENABLED: bool = False
    GITHUB_TOKEN: SecretStr | None = None
    GITHUB_REPO: str | None = None
    GITHUB_BRANCH: str | None = None
    GITHUB_LOOKBACK_HOURS: int = Field(default=24, ge=1, le=168)
    GITHUB_MAX_COMMITS: int = Field(default=10, ge=1, le=50)
    GITHUB_MAX_FILES_PER_COMMIT: int = Field(default=25, ge=1, le=100)
    GITHUB_TIMEOUT_SECONDS: int = Field(default=5, ge=1, le=30)

    model_config = SettingsConfigDict(
        env_file=ROOT_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator("GITHUB_TOKEN", "GITHUB_REPO", "GITHUB_BRANCH", mode="before")
    @classmethod
    def empty_string_to_none(cls, value):
        if isinstance(value, str) and not value.strip():
            return None
        return value.strip() if isinstance(value, str) else value

    @field_validator("GITHUB_REPO")
    @classmethod
    def validate_github_repo(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not GITHUB_REPO_PATTERN.fullmatch(value):
            raise ValueError(
                "GITHUB_REPO must be in 'owner/repo' format."
            )
        owner, repo = value.split("/", 1)
        if owner in {".", ".."} or repo in {".", ".."}:
            raise ValueError("GITHUB_REPO contains invalid path segments.")
        return value

    @field_validator("GITHUB_BRANCH")
    @classmethod
    def validate_github_branch(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if (
            not GITHUB_BRANCH_PATTERN.fullmatch(value)
            or "//" in value
            or ".." in value
            or value.startswith("-")
            or value.startswith("/")
            or value.endswith("/")
            or value.endswith(".")
            or value.endswith(".lock")
        ):
            raise ValueError("GITHUB_BRANCH is not a valid git branch name.")

        segments = value.split("/")
        for segment in segments:
            if (
                not segment
                or segment.startswith(".")
                or segment.endswith(".")
                or segment.endswith(".lock")
            ):
                raise ValueError("GITHUB_BRANCH is not a valid git branch name.")

        return value

    @property
    def database_url(self):
        return (
            f"postgresql+psycopg://{self.POSTGRES_USER}:"
            f"{self.POSTGRES_PASSWORD}@{self.POSTGRES_HOST}:"
            f"{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )

    @property
    def github_configured(self) -> bool:
        return bool(
            self.GITHUB_ENABLED
            and self.GITHUB_REPO is not None
            and self.GITHUB_TOKEN is not None
        )


settings = Settings()

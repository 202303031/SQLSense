"""Runtime settings: secrets from env/.env, tunables from config.yaml."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
DEV_JWT_SECRET = "dev-only-insecure-secret"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", extra="ignore")

    database_url: str = "postgresql+psycopg://app_owner:changeme@localhost:5433/sqlsense"
    jwt_secret: str = DEV_JWT_SECRET
    jwt_ttl_days: int = 7

    google_api_key: str | None = None
    groq_api_key: str | None = None
    anthropic_api_key: str | None = None
    ollama_api_base: str | None = None

    config_path: Path = REPO_ROOT / "config.yaml"
    cors_origins: str = "http://localhost:5173"
    # Comma-separated emails that get the admin role on registration.
    admin_emails: str = ""

    def is_admin_email(self, email: str) -> bool:
        return email.strip().lower() in {e.strip().lower() for e in self.admin_emails.split(",") if e.strip()}


@lru_cache
def get_settings() -> Settings:
    return Settings()


@lru_cache
def get_app_config() -> dict[str, Any]:
    with open(get_settings().config_path) as f:
        return yaml.safe_load(f) or {}


def cfg(*path: str, default: Any = None) -> Any:
    """Read a nested key from config.yaml, e.g. cfg("agent", "row_limit")."""
    node: Any = get_app_config()
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return default
        node = node[key]
    return node

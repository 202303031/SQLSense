"""Runtime settings: secrets from env/.env, tunables from config.yaml."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
DEV_JWT_SECRET = "dev-only-insecure-secret"
# Dev-only defaults for the login roles migration d1e2f3a4b5c6 creates. Set SQLSENSE_APP_PASSWORD
# and SANDBOX_DB_PASSWORD (before migrating) for anything but local development.
DEV_APP_PASSWORD = "sqlsense-app-dev-password"
DEV_SANDBOX_PASSWORD = "sqlsense-sandbox-dev-password"

APP_ROLE = "sqlsense_app"                 # the API runtime: not a superuser
SANDBOX_RO_ROLE = "sqlsense_sandbox_ro"   # runs every read of user SQL
SANDBOX_RW_ROLE = "sqlsense_sandbox_rw"   # runs preview dry runs (always rolled back)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", extra="ignore")

    # The API runtime connection; should log in as `sqlsense_app` (see README, "Database roles").
    database_url: str = "postgresql+psycopg://app_owner:changeme@localhost:5433/sqlsense"
    # Alembic only: a superuser / database owner. Defaults to database_url.
    migration_database_url: str | None = None
    # Sandbox connections for user SQL. Default: database_url with the sandbox role and password.
    sandbox_ro_url: str | None = None
    sandbox_rw_url: str | None = None
    # Passwords the migration gives the login roles it creates (dev defaults above when unset).
    sqlsense_app_password: str | None = None
    sandbox_db_password: str | None = None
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

    @property
    def migration_url(self) -> str:
        return self.migration_database_url or self.database_url

    def sandbox_url(self, mode: str) -> str:
        explicit = self.sandbox_ro_url if mode == "ro" else self.sandbox_rw_url
        if explicit:
            return explicit
        from sqlalchemy.engine import make_url

        role = SANDBOX_RO_ROLE if mode == "ro" else SANDBOX_RW_ROLE
        url = make_url(self.database_url).set(username=role, password=self.sandbox_db_password or DEV_SANDBOX_PASSWORD)
        return url.render_as_string(hide_password=False)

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

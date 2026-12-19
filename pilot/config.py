"""Pilot configuration. Fails closed: pilot mode with missing required
configuration raises ConfigError at startup — never falls back to open
access."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


class ConfigError(RuntimeError):
    pass


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def app_mode() -> str:
    """'demo' or 'pilot'. DEMO_MODE=1 forces demo (back-compat).

    With APP_MODE unset, pilot is chosen only when a pilot DATABASE_URL is
    configured; a fresh clone gets the synthetic demo instead of an error.
    An explicit APP_MODE=pilot still fails closed on missing config."""
    if _env("DEMO_MODE").lower() in {"1", "true", "yes"}:
        return "demo"
    mode = _env("APP_MODE").lower() or (
        "pilot" if _env("DATABASE_URL") else "demo")
    return "demo" if mode == "demo" else "pilot"


def auth_mode() -> str:
    return _env("AUTH_MODE", "oidc").lower()


def env_name() -> str:
    return _env("ENV", "local").lower()


@dataclass(frozen=True)
class PilotConfig:
    database_url: str
    auth_mode: str
    env: str
    ai_provider_enabled: bool
    upload_daily_quota: int
    ai_daily_quota: int
    max_upload_bytes: int
    retention_days: int
    show_financing_range_to_merchant: bool = False
    s3_bucket: str = ""
    s3_prefix: str = "bolo-credit"
    local_file_dir: str = field(
        default_factory=lambda: _env("PILOT_FILE_DIR",
                                     os.path.expanduser("~/.bolo_credit/files")))

    @staticmethod
    def load() -> "PilotConfig":
        if app_mode() != "pilot":
            raise ConfigError("PilotConfig.load() called in demo mode")
        am = auth_mode()
        env = env_name()
        if am == "dev_fake":
            if not (env == "local"):
                raise ConfigError(
                    "AUTH_MODE=dev_fake is only allowed with APP_MODE=pilot "
                    "and ENV=local. Refusing to start.")
        elif am != "oidc":
            raise ConfigError(f"Unknown AUTH_MODE '{am}' (expected oidc|dev_fake)")
        db_url = _env("DATABASE_URL")
        if not db_url:
            raise ConfigError(
                "DATABASE_URL is required in pilot mode (e.g. "
                "postgresql+psycopg://... or sqlite:///pilot.db). "
                "Pilot mode fails closed without a database.")
        return PilotConfig(
            database_url=db_url,
            auth_mode=am,
            env=env,
            ai_provider_enabled=_env("AI_PROVIDER_ENABLED", "1").lower()
            in {"1", "true", "yes"},
            upload_daily_quota=int(_env("UPLOAD_DAILY_QUOTA", "20") or 20),
            ai_daily_quota=int(_env("AI_DAILY_QUOTA", "60") or 60),
            max_upload_bytes=int(_env("MAX_UPLOAD_BYTES", str(10 * 1024 * 1024))
                                 or 10 * 1024 * 1024),
            retention_days=int(_env("RETENTION_DAYS", "365") or 365),
            show_financing_range_to_merchant=_env(
                "SHOW_FINANCING_RANGE_TO_MERCHANT").lower() in {"1", "true", "yes"},
            s3_bucket=_env("S3_BUCKET"),
            s3_prefix=_env("S3_PREFIX", "bolo-credit"),
            local_file_dir=_env("PILOT_FILE_DIR",
                                os.path.expanduser("~/.bolo_credit/files")),
        )

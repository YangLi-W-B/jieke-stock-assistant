from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_data_dir() -> Path:
    # Project root / data (backend/app/core/config.py -> parents[3] == repo root)
    return Path(__file__).resolve().parents[3] / "data"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="APP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = Field(default="127.0.0.1")
    port: int = Field(default=8000)
    data_dir: Path = Field(default_factory=_default_data_dir)
    secret_key: Optional[str] = Field(default=None)
    access_token: Optional[str] = Field(default=None)
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:4173",
            "http://localhost:4173",
        ]
    )
    provider_cooldown_seconds: int = Field(default=60)
    intraday_quote_interval_seconds: int = Field(default=3)
    intraday_full_snapshot_interval_seconds: int = Field(default=10)
    intraday_overview_interval_seconds: int = Field(default=15)
    enable_poller: bool = Field(default=True)
    enable_scheduler: bool = Field(default=True)

    @property
    def sqlite_path(self) -> Path:
        return self.data_dir / "app.db"

    @property
    def duckdb_path(self) -> Path:
        return self.data_dir / "market.duckdb"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "cache").mkdir(parents=True, exist_ok=True)
        (self.data_dir / "tmp_slices").mkdir(parents=True, exist_ok=True)

    def resolve_secret_key(self) -> str:
        if self.secret_key:
            return self.secret_key
        self.ensure_dirs()
        key_file = self.data_dir / ".secret_key"
        if key_file.exists():
            return key_file.read_text(encoding="utf-8").strip()
        generated = secrets.token_urlsafe(32)
        key_file.write_text(generated, encoding="utf-8")
        return generated


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_dirs()
    return settings

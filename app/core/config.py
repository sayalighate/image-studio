"""Runtime configuration, read from STUDIO_* environment variables."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="STUDIO_", env_file=".env", extra="ignore")

    data_dir: Path = Path("data")
    bundled_fonts_dir: Path = ROOT / "fonts"
    presets_dir: Path = ROOT / "presets"
    ui_dir: Path = ROOT / "ui" / "dist"  # built web UI, served at /ui when present

    # Secrets: comma separated plaintext keys or "sha256:<hex>" digests. Never commit.
    api_keys: str = ""
    figma_token: str = ""
    webhook_secret: str = ""

    # Limits (spec defaults)
    max_upload_bytes: int = 20 * 1024 * 1024
    max_image_px: int = 8000
    render_timeout_s: float = 30.0
    max_parallel_renders: int = 2
    rate_limit_per_min: int = 60
    batch_max_rows: int = 500
    max_queue_depth: int = 64

    # SSRF allowlists (hosts, comma separated). Empty means "nothing allowed".
    allowed_image_hosts: str = ""
    allowed_figma_hosts: str = "api.figma.com"
    allowed_rss_hosts: str = ""
    allowed_webhook_hosts: str = ""
    # Test/dev only: permit private addresses for allowlisted hosts.
    allow_private_network: bool = False

    mcp_allowed_hosts: str = "localhost:*,127.0.0.1:*"  # add your public host for HTTPS
    watch_dir: Path | None = None
    watch_interval_s: float = 2.0
    scheduler_enabled: bool = True
    docs_enabled: bool = False  # serve /docs and /openapi.json (off by default)
    backup_keep: int = 7

    log_level: str = "INFO"
    chromium_args: list[str] = Field(
        default_factory=lambda: [
            "--font-render-hinting=none",
            "--disable-gpu",
            "--disable-lcd-text",
            "--force-color-profile=srgb",
            "--hide-scrollbars",
            "--disable-dev-shm-usage",
        ]
    )
    chromium_no_sandbox: bool = False  # set true inside the container image

    @property
    def db_path(self) -> Path:
        return self.data_dir / "studio.db"

    @property
    def assets_dir(self) -> Path:
        return self.data_dir / "assets"

    @property
    def user_fonts_dir(self) -> Path:
        return self.data_dir / "fonts"

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    def hosts(self, raw: str) -> frozenset[str]:
        return frozenset(h.strip().lower() for h in raw.split(",") if h.strip())

    def ensure_dirs(self) -> None:
        for d in (
            self.data_dir,
            self.assets_dir,
            self.user_fonts_dir,
            self.jobs_dir,
            self.backups_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    return Settings()

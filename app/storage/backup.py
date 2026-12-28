"""Consistent backups: SQLite online backup + assets + uploaded fonts in one tar.gz."""

from __future__ import annotations

import tarfile
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from app.core.config import Settings
from app.storage.db import Store


def make_backup(settings: Settings, store: Store) -> Path:
    settings.backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    dest = settings.backups_dir / f"studio-{stamp}.tar.gz"
    with tempfile.TemporaryDirectory() as tmp:
        snap = Path(tmp) / "studio.db"
        store.backup_to(snap)
        with tarfile.open(dest, "w:gz") as tar:
            tar.add(snap, arcname="studio.db")
            for sub in (settings.assets_dir, settings.user_fonts_dir):
                if sub.is_dir():
                    tar.add(sub, arcname=sub.name)
    prune(settings.backups_dir, settings.backup_keep)
    return dest


def prune(directory: Path, keep: int) -> list[Path]:
    files = sorted(directory.glob("studio-*.tar.gz"))
    removed = files[: max(0, len(files) - keep)]
    for f in removed:
        f.unlink()
    return removed


def restore(archive: Path, data_dir: Path) -> None:
    """Extract a backup into an (empty or stopped) data dir. Rejects path traversal."""
    data_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:gz") as tar:
        tar.extractall(data_dir, filter="data")

"""SQLite storage: presets (with version history), assets, fonts, keys, jobs, schedules."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS presets(
  name TEXT PRIMARY KEY, version INTEGER NOT NULL, definition TEXT NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS preset_versions(
  name TEXT NOT NULL, version INTEGER NOT NULL, definition TEXT NOT NULL,
  created_at TEXT NOT NULL, PRIMARY KEY(name, version));
CREATE TABLE IF NOT EXISTS assets(
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, filename TEXT NOT NULL, mime TEXT NOT NULL,
  size INTEGER NOT NULL, width INTEGER, height INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS fonts(
  id TEXT PRIMARY KEY, family TEXT NOT NULL, wmin INTEGER NOT NULL, wmax INTEGER NOT NULL,
  italic INTEGER NOT NULL, ext TEXT NOT NULL, filename TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS api_keys(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, hash TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobs(
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL, total INTEGER NOT NULL DEFAULT 0,
  done INTEGER NOT NULL DEFAULT 0, result TEXT, error TEXT, webhook_url TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS schedules(
  id TEXT PRIMARY KEY, spec TEXT NOT NULL, cron TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
  last_run TEXT, created_at TEXT NOT NULL);
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path | str) -> None:
        self.path = str(path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    def _all(self, sql: str, args: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, args).fetchall()

    def _one(self, sql: str, args: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        with self._lock:
            row: sqlite3.Row | None = self._conn.execute(sql, args).fetchone()
            return row

    def _exec(self, sql: str, args: tuple[Any, ...] = ()) -> int:
        with self._lock:
            return self._conn.execute(sql, args).rowcount

    # ------------------------------------------------------------------ presets
    def get_preset(self, name: str, version: int | None = None) -> dict[str, Any] | None:
        if version is None:
            row = self._one("SELECT definition FROM presets WHERE name=?", (name,))
        else:
            row = self._one("SELECT definition FROM preset_versions WHERE name=? AND version=?", (name, version))
        return json.loads(row["definition"]) if row else None

    def list_presets(self) -> list[dict[str, Any]]:
        rows = self._all("SELECT name, version, definition, updated_at FROM presets ORDER BY name")
        out = []
        for r in rows:
            d = json.loads(r["definition"])
            out.append(
                {
                    "name": r["name"],
                    "version": r["version"],
                    "description": d.get("description"),
                    "updated_at": r["updated_at"],
                }
            )
        return out

    def preset_versions(self, name: str) -> list[int]:
        rows = self._all("SELECT version FROM preset_versions WHERE name=? ORDER BY version", (name,))
        return [r["version"] for r in rows]

    def save_preset(self, definition: dict[str, Any], *, create: bool) -> None:
        """Insert (create=True, fails if present) or replace the current version."""
        name, version = definition["name"], definition["version"]
        blob = json.dumps(definition, sort_keys=True, ensure_ascii=False)
        ts = now()
        with self.tx() as c:
            exists = c.execute("SELECT 1 FROM presets WHERE name=?", (name,)).fetchone()
            if create and exists:
                raise KeyError(name)
            if exists:
                c.execute(
                    "UPDATE presets SET version=?, definition=?, updated_at=? WHERE name=?",
                    (version, blob, ts, name),
                )
            else:
                c.execute(
                    "INSERT INTO presets(name, version, definition, created_at, updated_at) VALUES(?,?,?,?,?)",
                    (name, version, blob, ts, ts),
                )
            c.execute(
                "INSERT OR REPLACE INTO preset_versions(name, version, definition, created_at) VALUES(?,?,?,?)",
                (name, version, blob, ts),
            )

    def delete_preset(self, name: str) -> bool:
        with self.tx() as c:
            c.execute("DELETE FROM preset_versions WHERE name=?", (name,))
            return c.execute("DELETE FROM presets WHERE name=?", (name,)).rowcount > 0

    # ------------------------------------------------------------------ assets / fonts
    def add_asset(self, row: dict[str, Any]) -> None:
        self._insert_named(
            "INSERT OR IGNORE INTO assets(id, kind, filename, mime, size, width, height, created_at)"
            " VALUES(:id,:kind,:filename,:mime,:size,:width,:height,:created_at)",
            {**row, "created_at": now()},
        )

    def _insert_named(self, sql: str, params: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(sql, params)

    def get_asset(self, asset_id: str) -> dict[str, Any] | None:
        row = self._one("SELECT * FROM assets WHERE id=?", (asset_id,))
        return dict(row) if row else None

    def list_assets(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self._all("SELECT * FROM assets ORDER BY created_at, id")]

    def add_font(self, row: dict[str, Any]) -> None:
        self._insert_named(
            "INSERT OR IGNORE INTO fonts(id, family, wmin, wmax, italic, ext, filename, created_at)"
            " VALUES(:id,:family,:wmin,:wmax,:italic,:ext,:filename,:created_at)",
            {**row, "created_at": now()},
        )

    def list_fonts(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self._all("SELECT * FROM fonts ORDER BY family, wmin")]

    # ------------------------------------------------------------------ api keys
    def add_api_key(self, name: str, digest: str) -> None:
        self._exec(
            "INSERT OR IGNORE INTO api_keys(name, hash, created_at) VALUES(?,?,?)",
            (name, digest, now()),
        )

    def api_key_hashes(self) -> set[str]:
        return {r["hash"] for r in self._all("SELECT hash FROM api_keys")}

    def list_api_keys(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self._all("SELECT id, name, created_at FROM api_keys ORDER BY id")]

    def delete_api_key(self, key_id: int) -> bool:
        return self._exec("DELETE FROM api_keys WHERE id=?", (key_id,)) > 0

    # ------------------------------------------------------------------ jobs
    def create_job(self, job_id: str, kind: str, total: int, webhook_url: str | None) -> None:
        ts = now()
        self._exec(
            "INSERT INTO jobs(id, kind, status, total, done, webhook_url, created_at, updated_at)"
            " VALUES(?,?,?,?,0,?,?,?)",
            (job_id, kind, "queued", total, webhook_url, ts, ts),
        )

    def update_job(self, job_id: str, **fields: Any) -> None:
        allowed = {"status", "done", "result", "error", "total"}
        keys = [k for k in fields if k in allowed]
        sets = ", ".join(f"{k}=?" for k in keys)
        self._exec(
            f"UPDATE jobs SET {sets}, updated_at=? WHERE id=?",  # noqa: S608 - keys whitelisted
            (*[fields[k] for k in keys], now(), job_id),
        )

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        row = self._one("SELECT * FROM jobs WHERE id=?", (job_id,))
        return dict(row) if row else None

    # ------------------------------------------------------------------ schedules
    def add_schedule(self, sid: str, spec: dict[str, Any], cron: str) -> None:
        self._exec(
            "INSERT INTO schedules(id, spec, cron, enabled, created_at) VALUES(?,?,?,1,?)",
            (sid, json.dumps(spec), cron, now()),
        )

    def list_schedules(self) -> list[dict[str, Any]]:
        out = []
        for r in self._all("SELECT * FROM schedules ORDER BY created_at, id"):
            d = dict(r)
            d["spec"] = json.loads(d["spec"])
            out.append(d)
        return out

    def mark_schedule_run(self, sid: str, minute: str) -> None:
        self._exec("UPDATE schedules SET last_run=? WHERE id=?", (minute, sid))

    def delete_schedule(self, sid: str) -> bool:
        return self._exec("DELETE FROM schedules WHERE id=?", (sid,)) > 0

    # ------------------------------------------------------------------ backup
    def backup_to(self, dest: Path) -> None:
        with self._lock:
            target = sqlite3.connect(str(dest))
            try:
                self._conn.backup(target)
            finally:
                target.close()

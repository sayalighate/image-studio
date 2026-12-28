"""Watch folder: drop rows into <watch>/<preset>/*.csv|json to render a batch ZIP."""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from app.automation.batch import BatchSpec, Source, build_zip, render_rows
from app.core.errors import StudioError

if TYPE_CHECKING:
    from app.core.container import Container

log = logging.getLogger("studio.watch")
RESERVED = {"_out", "_done", "_failed"}
MAX_FILE = 5 * 1024 * 1024


class Watcher:
    def __init__(self, box: Container, root: Path, settle_s: float = 1.0) -> None:
        self.box = box
        self.root = root
        self.settle_s = settle_s
        root.mkdir(parents=True, exist_ok=True)

    def pending(self) -> list[Path]:
        out = []
        now = time.time()
        for d in sorted(p for p in self.root.iterdir() if p.is_dir() and p.name not in RESERVED):
            for f in sorted(d.iterdir()):
                if f.is_file() and f.suffix.lower() in {".csv", ".json"} and now - f.stat().st_mtime >= self.settle_s:
                    out.append(f)
        return out

    async def process(self, f: Path) -> Path | None:
        preset = f.parent.name
        kind: Literal["csv", "json"] = "csv" if f.suffix.lower() == ".csv" else "json"
        try:
            if f.stat().st_size > MAX_FILE:
                raise StudioError("input file is too large", code="payload_too_large")
            spec = BatchSpec(
                preset=preset,
                source=Source(type=kind, data=f.read_text(encoding="utf-8")),
            )
            files, report = await render_rows(self.box, spec)
            out_dir = self.root / "_out"
            out_dir.mkdir(exist_ok=True)
            out = out_dir / f"{preset}-{f.stem}.zip"
            out.write_bytes(build_zip(files, report))
            done = self.root / "_done" / preset
            done.mkdir(parents=True, exist_ok=True)
            shutil.move(str(f), str(done / f.name))
            return out
        except (StudioError, UnicodeDecodeError, OSError) as e:
            failed = self.root / "_failed" / preset
            failed.mkdir(parents=True, exist_ok=True)
            msg = e.message if isinstance(e, StudioError) else str(e)
            (failed / f"{f.name}.error.txt").write_text(msg, encoding="utf-8")
            shutil.move(str(f), str(failed / f.name))
            log.warning("watch file failed", extra={"file": f.name, "error": msg})
            return None

    async def run_once(self) -> list[Path]:
        outs = []
        for f in self.pending():
            res = await self.process(f)
            if res:
                outs.append(res)
        return outs

    async def run(self) -> None:
        while True:
            try:
                await self.run_once()
            except Exception:
                log.exception("watcher iteration failed")
            await asyncio.sleep(self.box.settings.watch_interval_s)

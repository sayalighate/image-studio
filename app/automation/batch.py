"""Batch rendering from CSV / JSON / RSS rows, with jobs and webhooks."""

from __future__ import annotations

import asyncio
import csv
import hashlib
import hmac
import io
import json
import logging
import uuid
from typing import TYPE_CHECKING, Any, Literal

from defusedxml import ElementTree as DET
from defusedxml.common import DefusedXmlException
from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import NotFoundError, StudioError, ValidationFailed
from app.core.security import check_url, safe_fetch
from app.renderer import encode

if TYPE_CHECKING:
    from app.core.container import Container

log = logging.getLogger("studio.batch")


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["csv", "json", "rss"]
    data: str | None = None
    url: str | None = None
    mapping: dict[str, str] = Field(default_factory=dict)  # variable -> column


class BatchSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    preset: str
    source: Source
    format: str = "png"
    quality: int = 90
    size: str | None = None
    webhook_url: str | None = None


def _text(el: Any, *names: str) -> str:
    for n in names:
        found = el.find(n)
        if found is not None:
            if found.text and found.text.strip():
                return str(found.text.strip())
            href = found.get("href")
            if href:
                return str(href)
    return ""


def parse_rss(body: bytes) -> list[dict[str, Any]]:
    try:
        root = DET.fromstring(body, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (DefusedXmlException, ValueError, Exception) as e:
        raise ValidationFailed(f"invalid feed XML: {e}", "source.url") from e
    ns = "{http://www.w3.org/2005/Atom}"
    items = root.findall(".//item") or root.findall(f".//{ns}entry")
    rows = []
    for it in items:
        is_atom = it.tag.startswith(ns)
        p = ns if is_atom else ""
        rows.append(
            {
                "title": _text(it, f"{p}title"),
                "link": _text(it, f"{p}link"),
                "description": _text(it, f"{p}summary", f"{p}content") if is_atom else _text(it, "description"),
                "date": _text(it, f"{p}updated", f"{p}published") if is_atom else _text(it, "pubDate"),
                "id": _text(it, f"{p}id") if is_atom else _text(it, "guid"),
            }
        )
    if not rows:
        raise ValidationFailed("feed contains no items", "source.url")
    return rows


async def load_rows(box: Container, source: Source) -> list[dict[str, Any]]:
    limit = box.settings.batch_max_rows
    rows: list[dict[str, Any]]
    if source.type == "rss":
        if not source.url:
            raise ValidationFailed("rss source needs a url", "source.url")
        status, body, _ = await safe_fetch(
            source.url,
            box.settings.hosts(box.settings.allowed_rss_hosts),
            max_bytes=box.settings.max_upload_bytes,
            allow_private=box.settings.allow_private_network,
            resolver=box.resolver,
            transport=box.transport,
        )
        if status != 200:
            raise ValidationFailed(f"feed returned HTTP {status}", "source.url")
        rows = parse_rss(body)
    else:
        if not source.data:
            raise ValidationFailed(f"{source.type} source needs data", "source.data")
        try:
            if source.type == "csv":
                rows = list(csv.DictReader(io.StringIO(source.data.lstrip("\ufeff"))))
            else:
                obj = json.loads(source.data)
                rows = obj["rows"] if isinstance(obj, dict) and "rows" in obj else obj
        except (ValueError, KeyError, csv.Error) as e:
            raise ValidationFailed(f"cannot parse {source.type} data: {e}", "source.data") from e
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ValidationFailed("rows must be a list of objects", "source.data")
    if not rows:
        raise ValidationFailed("source has no rows", "source")
    if len(rows) > limit:
        raise ValidationFailed(f"batch has {len(rows)} rows, the limit is {limit}", "source", code="batch_too_large")
    return rows


def row_variables(
    box: Container, preset_vars: set[str], row: dict[str, Any], mapping: dict[str, str]
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for var in preset_vars:
        col = mapping.get(var, var)
        if col in row and row[col] not in (None, ""):
            out[var] = row[col]
    return out


async def render_rows(box: Container, spec: BatchSpec) -> tuple[list[tuple[str, bytes]], list[dict[str, Any]]]:
    """Render every row. Returns (files, report rows). Failures do not stop the batch."""
    preset = box.service.get_preset(spec.preset)
    fmt = encode.normalize_format(spec.format)
    if fmt in {"zip"}:
        raise ValidationFailed("batch format must be png, jpeg, webp or pdf", "format")
    rows = await load_rows(box, spec.source)
    names = set(preset.variables)
    sem = asyncio.Semaphore(box.settings.max_parallel_renders)
    files: list[tuple[int, str, bytes]] = []
    report: list[dict[str, Any]] = [{} for _ in rows]

    async def one(i: int, row: dict[str, Any]) -> None:
        async with sem:
            try:
                res = await box.service.render(
                    preset,
                    row_variables(box, names, row, spec.source.mapping),
                    fmt=fmt, quality=spec.quality, size=spec.size,
                )  # fmt: skip
                ext = encode.EXT[res.format if res.format != "zip" else "png"]
                if len(res.images) > 1 and fmt != "pdf":
                    for img in res.images:
                        files.append((i, f"{spec.preset}-{i + 1:03d}-{img.name.rsplit('-', 1)[-1]}", img.png))
                else:
                    files.append((i, f"{spec.preset}-{i + 1:03d}.{ext}", res.data))
                report[i] = {"row": i + 1, "status": "ok", "sha256": res.sha256}
            except StudioError as e:
                report[i] = {"row": i + 1, "status": "error", **e.to_dict()}

    await asyncio.gather(*(one(i, r) for i, r in enumerate(rows)))
    files.sort(key=lambda t: (t[0], t[1]))
    return [(n, d) for _, n, d in files], report


def build_zip(files: list[tuple[str, bytes]], report: list[dict[str, Any]]) -> bytes:
    rep = json.dumps({"rows": report}, indent=2, sort_keys=True).encode()
    return encode.make_zip([*files, ("report.json", rep)])


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


async def notify(box: Container, url: str, payload: dict[str, Any], delays: tuple[float, ...] = (1, 4, 10)) -> bool:
    body = json.dumps(payload, sort_keys=True).encode()
    headers = {"Content-Type": "application/json", "User-Agent": "image-studio"}
    if box.settings.webhook_secret:
        headers["X-Studio-Signature"] = sign(box.settings.webhook_secret, body)
    allowed = box.settings.hosts(box.settings.allowed_webhook_hosts)
    for attempt in range(len(delays) + 1):
        try:
            status, _, _ = await safe_fetch(
                url, allowed, max_bytes=1024 * 1024, method="POST", headers=headers, content=body,
                allow_private=box.settings.allow_private_network, resolver=box.resolver,
                transport=box.transport, timeout=10,
            )  # fmt: skip
            if 200 <= status < 300:
                return True
            log.warning("webhook non-2xx", extra={"status": status, "attempt": attempt})
        except StudioError as e:
            log.warning("webhook blocked or failed", extra={"error": e.message, "attempt": attempt})
            if e.code == "url_blocked":
                return False
        except Exception as e:
            log.warning("webhook error", extra={"error": type(e).__name__, "attempt": attempt})
        if attempt < len(delays):
            await asyncio.sleep(delays[attempt])
    return False


class JobRunner:
    def __init__(self, box: Container) -> None:
        self.box = box
        self._tasks: set[asyncio.Task[None]] = set()
        self.webhook_delays: tuple[float, ...] = (1, 4, 10)

    def validate(self, spec: BatchSpec) -> None:
        self.box.service.get_preset(spec.preset)  # 404 early
        if spec.webhook_url:  # SSRF check at submit time too
            check_url(
                spec.webhook_url,
                self.box.settings.hosts(self.box.settings.allowed_webhook_hosts),
                allow_private=self.box.settings.allow_private_network,
                resolver=self.box.resolver,
            )

    def submit(self, spec: BatchSpec) -> str:
        self.validate(spec)
        job_id = uuid.uuid4().hex[:16]
        self.box.store.create_job(job_id, "batch", 0, spec.webhook_url)
        task = asyncio.create_task(self._run(job_id, spec))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return job_id

    async def wait_all(self) -> None:
        await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _run(self, job_id: str, spec: BatchSpec) -> None:
        store = self.box.store
        store.update_job(job_id, status="running")
        payload: dict[str, Any]
        try:
            files, report = await render_rows(self.box, spec)
            ok = sum(1 for r in report if r.get("status") == "ok")
            path = self.box.settings.jobs_dir / f"{job_id}.zip"
            self.box.settings.jobs_dir.mkdir(parents=True, exist_ok=True)
            path.write_bytes(build_zip(files, report))
            status = "done" if ok else "failed"
            result = {"total": len(report), "succeeded": ok, "failed": len(report) - ok,
                      "errors": [r for r in report if r.get("status") != "ok"][:50]}  # fmt: skip
            store.update_job(job_id, status=status, done=len(report), total=len(report),
                             result=json.dumps(result))  # fmt: skip
            payload = {"job_id": job_id, "status": status, **result}
        except StudioError as e:
            store.update_job(job_id, status="failed", error=json.dumps(e.to_dict()))
            payload = {"job_id": job_id, "status": "failed", "error": e.to_dict()}
        except Exception:
            log.exception("batch crashed", extra={"job_id": job_id})
            store.update_job(job_id, status="failed",
                             error=json.dumps({"code": "internal_error", "message": "batch failed"}))  # fmt: skip
            payload = {"job_id": job_id, "status": "failed"}
        if spec.webhook_url:
            await notify(self.box, spec.webhook_url, payload, self.webhook_delays)

    def get(self, job_id: str) -> dict[str, Any]:
        job = self.box.store.get_job(job_id)
        if job is None:
            raise NotFoundError(f"job '{job_id}' not found", "id")
        out = {k: job[k] for k in ("id", "kind", "status", "total", "done", "created_at", "updated_at")}
        out["result"] = json.loads(job["result"]) if job["result"] else None
        out["error"] = json.loads(job["error"]) if job["error"] else None
        return out

    def result_path(self, job_id: str) -> Any:
        job = self.get(job_id)
        if job["status"] not in {"done"}:
            raise NotFoundError(f"job '{job_id}' has no result (status: {job['status']})", "id")
        return self.box.settings.jobs_dir / f"{job_id}.zip"

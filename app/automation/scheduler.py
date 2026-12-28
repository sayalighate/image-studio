"""Cron-style scheduling of batch jobs (5 fields, UTC) and a polling loop."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from app.automation.batch import BatchSpec
from app.core.errors import StudioError, ValidationFailed

if TYPE_CHECKING:
    from app.core.container import Container

log = logging.getLogger("studio.scheduler")
_RANGES = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 6)]  # minute hour dom month dow (0=Sunday)


def _field(expr: str, lo: int, hi: int) -> set[int]:
    out: set[int] = set()
    for part in expr.split(","):
        step = 1
        if "/" in part:
            part, _, s = part.partition("/")
            step = int(s)
            if step < 1:
                raise ValueError("step must be >= 1")
        if part in {"*", ""}:
            a, b = lo, hi
        elif "-" in part:
            x, _, y = part.partition("-")
            a, b = int(x), int(y)
        else:
            a = b = int(part)
            if step != 1:
                b = hi
        if a < lo or b > hi or a > b:
            raise ValueError(f"value out of range {lo}-{hi}")
        out.update(range(a, b + 1, step))
    return out


def parse_cron(expr: str) -> list[set[int]]:
    parts = expr.split()
    if len(parts) != 5:
        raise ValidationFailed("cron needs 5 fields: minute hour day month weekday", "cron")
    try:
        sets = [_field(p, lo, hi) for p, (lo, hi) in zip(parts, _RANGES, strict=True)]
    except ValueError as e:
        raise ValidationFailed(f"invalid cron expression: {e}", "cron") from e
    return sets


def cron_matches(expr: str, when: datetime) -> bool:
    m, h, dom, mon, dow = parse_cron(expr)
    return (
        when.minute in m and when.hour in h and when.day in dom and when.month in mon and (when.isoweekday() % 7) in dow
    )


class Scheduler:
    def __init__(self, box: Container, interval: float = 20.0) -> None:
        self.box = box
        self.interval = interval

    def tick(self, now: datetime | None = None) -> list[str]:
        """Start due schedules once per minute. Returns started job ids."""
        now = (now or datetime.now(UTC)).replace(second=0, microsecond=0)
        minute = now.isoformat(timespec="minutes")
        started = []
        for s in self.box.store.list_schedules():
            if not s["enabled"] or s["last_run"] == minute:
                continue
            try:
                if not cron_matches(s["cron"], now):
                    continue
                self.box.store.mark_schedule_run(s["id"], minute)
                started.append(self.box.jobs.submit(BatchSpec.model_validate(s["spec"])))
            except StudioError as e:
                log.warning("schedule skipped", extra={"schedule": s["id"], "error": e.message})
        return started

    async def run(self) -> None:
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("scheduler tick failed")
            await asyncio.sleep(self.interval)

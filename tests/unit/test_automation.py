from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from app.automation.batch import (
    BatchSpec,
    Source,
    build_zip,
    load_rows,
    notify,
    parse_rss,
    render_rows,
    row_variables,
    sign,
)
from app.automation.resize import parse_size, resize_preset
from app.automation.scheduler import Scheduler, cron_matches, parse_cron
from app.automation.watcher import Watcher
from app.core.config import Settings
from app.core.container import Container
from app.core.errors import NotFoundError, ValidationFailed
from app.core.variables import parse_preset
from app.storage.backup import make_backup, prune, restore
from tests.conftest import fake_resolver, make_settings, simple_def


# ---------------------------------------------------------------- cron
def test_cron_parse_and_match() -> None:
    t = datetime(2025, 3, 3, 9, 30, tzinfo=UTC)  # Monday
    assert cron_matches("30 9 * * 1", t)
    assert cron_matches("*/15 8-10 * * *", t)
    assert cron_matches("0,30 * 1-5 3 *", t)
    assert not cron_matches("31 9 * * *", t)
    assert not cron_matches("30 9 * * 0", t)
    for bad in ("* * * *", "61 * * * *", "*/0 * * * *", "a * * * *", "5-2 * * * *", "0 0 * * 7"):
        with pytest.raises(ValidationFailed):
            parse_cron(bad)


# ---------------------------------------------------------------- resize
def test_parse_size_and_resize() -> None:
    assert parse_size("1080x1350") == (1080, 1350)
    for bad in ("100x100", "abc", "1080x"):
        with pytest.raises(ValidationFailed):
            parse_size(bad)
    d = simple_def()
    d["layers"].append({"type": "code", "value": "x", "box": [0, 0, 540, 540], "font_size": 20})
    d["safe_zone"] = {"top": 100, "bottom": 100}
    p = parse_preset(d)
    r = resize_preset(p, 1080, 1920)
    assert (r.canvas.width, r.canvas.height) == (1080, 1920)
    assert r.layers[0].box == (60, 107, 960, 533)
    assert r.layers[0].size == (30, 120)  # width unchanged: scale = min(1, 1.78) = 1
    assert r.safe_zone.top == 178  # type: ignore[union-attr]
    wide = resize_preset(p, 1600, 900)
    assert wide.layers[0].size == (25, 100)
    assert wide.layers[1].font_size == 17  # type: ignore[union-attr]
    assert resize_preset(p, 1080, 1080) is p


# ---------------------------------------------------------------- sources
RSS = b"""<rss><channel><item><title>One</title><link>https://x/1</link><description>d1</description>
<pubDate>Mon</pubDate><guid>g1</guid></item><item><title>Two</title></item></channel></rss>"""
ATOM = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>A</title><link href="https://x/a"/>
<summary>s</summary><updated>2025</updated><id>i</id></entry></feed>"""


def test_parse_rss_and_atom() -> None:
    rows = parse_rss(RSS)
    assert rows[0] == {
        "title": "One",
        "link": "https://x/1",
        "description": "d1",
        "date": "Mon",
        "id": "g1",
    }
    assert rows[1]["title"] == "Two"
    atom = parse_rss(ATOM)
    assert atom[0]["link"] == "https://x/a" and atom[0]["description"] == "s"
    with pytest.raises(ValidationFailed):
        parse_rss(b"<rss/>")
    with pytest.raises(ValidationFailed):
        parse_rss(b'<!DOCTYPE r [<!ENTITY x "y">]><rss>&x;</rss>')


async def test_load_rows_formats_limits_and_ssrf(box: Container) -> None:
    csv_rows = await load_rows(box, Source(type="csv", data="title,x\nA,1\nB,2\n"))
    assert [r["title"] for r in csv_rows] == ["A", "B"]
    js = await load_rows(box, Source(type="json", data=json.dumps({"rows": [{"title": "A"}]})))
    assert js == [{"title": "A"}]
    with pytest.raises(ValidationFailed, match="limit is 500") as e:
        await load_rows(box, Source(type="json", data=json.dumps([{"a": 1}] * 501)))
    assert e.value.code == "batch_too_large"
    for src in (
        Source(type="csv"),
        Source(type="json", data="[1,2]"),
        Source(type="json", data="{"),
        Source(type="csv", data="a,b\n"),
        Source(type="rss"),
    ):
        with pytest.raises(ValidationFailed):
            await load_rows(box, src)
    # RSS: allowlisted host works through the mock transport, private host is blocked
    box.transport = httpx.MockTransport(lambda r: httpx.Response(200, content=RSS))
    rows = await load_rows(box, Source(type="rss", url="https://feeds.example/rss"))
    assert len(rows) == 2
    with pytest.raises(ValidationFailed, match="not in the allowed host list"):
        await load_rows(box, Source(type="rss", url="https://other.example/rss"))
    with pytest.raises(ValidationFailed, match="private"):
        await load_rows(box, Source(type="rss", url="https://10.0.0.1/rss"))
    box.transport = httpx.MockTransport(lambda r: httpx.Response(500))
    with pytest.raises(ValidationFailed, match="HTTP 500"):
        await load_rows(box, Source(type="rss", url="https://feeds.example/rss"))


def test_row_variables_mapping(box: Container) -> None:
    out = row_variables(box, {"title", "sub"}, {"Name": "A", "sub": "", "z": "1"}, {"title": "Name"})
    assert out == {"title": "A"}


# ---------------------------------------------------------------- batch end to end
async def test_render_rows_reports_failures_and_zips(box: Container) -> None:
    box.service.create_preset(simple_def("b1"))
    spec = BatchSpec(preset="b1", source=Source(type="csv", data="title\nHello\n\nWorld\n"))
    files, report = await render_rows(box, spec)
    assert [n for n, _ in files] == ["b1-001.png", "b1-002.png"] or len(files) == 2
    spec2 = BatchSpec(preset="b1", source=Source(type="json", data=json.dumps([{"title": "ok"}, {"nope": 1}])))
    files, report = await render_rows(box, spec2)
    assert [r["status"] for r in report] == ["ok", "error"]
    assert report[1]["field"] == "variables.title"
    import io
    import zipfile

    names = zipfile.ZipFile(io.BytesIO(build_zip(files, report))).namelist()
    assert names == ["b1-001.png", "report.json"]
    with pytest.raises(ValidationFailed):
        await render_rows(box, BatchSpec(preset="b1", format="zip", source=Source(type="csv", data="title\nA")))


async def test_job_runner_with_webhook(box: Container) -> None:
    box.service.create_preset(simple_def("b2"))
    calls: list[httpx.Request] = []

    def hook(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        return httpx.Response(200)

    box.transport = httpx.MockTransport(hook)
    box.jobs.webhook_delays = (0,)
    spec = BatchSpec(
        preset="b2",
        webhook_url="https://hooks.example/done",
        source=Source(type="json", data=json.dumps([{"title": "A"}, {"title": "B"}])),
    )
    job_id = box.jobs.submit(spec)
    await box.jobs.wait_all()
    job = box.jobs.get(job_id)
    assert job["status"] == "done" and job["result"]["succeeded"] == 2
    assert box.jobs.result_path(job_id).exists()
    assert len(calls) == 1
    body = calls[0].content
    assert calls[0].headers["X-Studio-Signature"] == sign("whsec", body)
    assert json.loads(body)["job_id"] == job_id
    # all rows invalid -> failed job
    bad = box.jobs.submit(BatchSpec(preset="b2", source=Source(type="json", data='[{"x":1}]')))
    await box.jobs.wait_all()
    assert box.jobs.get(bad)["status"] == "failed"
    with pytest.raises(Exception, match="no result"):
        box.jobs.result_path(bad)
    with pytest.raises(Exception, match="not found"):
        box.jobs.get("missing")


async def test_webhook_blocks_private_hosts_and_retries(box: Container) -> None:
    with pytest.raises(NotFoundError):
        box.jobs.validate(BatchSpec(preset="x", source=Source(type="csv", data="a")))
    box.service.create_preset(simple_def("b3"))
    with pytest.raises(ValidationFailed, match="not in the allowed host list"):
        box.jobs.validate(
            BatchSpec(preset="b3", webhook_url="https://evil.test/x", source=Source(type="csv", data="a"))
        )
    with pytest.raises(ValidationFailed, match="private"):
        box.jobs.validate(
            BatchSpec(preset="b3", webhook_url="https://127.0.0.1/x", source=Source(type="csv", data="a"))
        )
    attempts = []

    def flaky(req: httpx.Request) -> httpx.Response:
        attempts.append(1)
        return httpx.Response(500 if len(attempts) < 3 else 204)

    box.transport = httpx.MockTransport(flaky)
    assert await notify(box, "https://hooks.example/x", {"a": 1}, delays=(0, 0, 0))
    assert len(attempts) == 3
    box.transport = httpx.MockTransport(lambda r: httpx.Response(500))
    assert not await notify(box, "https://hooks.example/x", {"a": 1}, delays=(0,))
    assert not await notify(box, "https://127.0.0.1/x", {"a": 1}, delays=(0,))


# ---------------------------------------------------------------- watcher & scheduler
async def test_watcher_processes_and_quarantines(box: Container, tmp_path: Path) -> None:
    box.service.create_preset(simple_def("w1"))
    root = tmp_path / "watch"
    w = Watcher(box, root, settle_s=0)
    (root / "w1").mkdir(parents=True)
    (root / "w1" / "rows.csv").write_text("title\nA\nB\n", encoding="utf-8")
    (root / "w1" / "ignored.txt").write_text("x")
    (root / "ghost").mkdir()
    (root / "ghost" / "rows.json").write_text("[{}]", encoding="utf-8")
    outs = await w.run_once()
    assert [o.name for o in outs] == ["w1-rows.zip"] and outs[0].exists()
    assert (root / "_done" / "w1" / "rows.csv").exists()
    assert (root / "_failed" / "ghost" / "rows.json.error.txt").exists()
    assert await w.run_once() == []
    young = Watcher(box, root, settle_s=3600)
    (root / "w1" / "new.csv").write_text("title\nA\n", encoding="utf-8")
    assert young.pending() == []


async def test_scheduler_tick_runs_once_per_minute(box: Container) -> None:
    box.service.create_preset(simple_def("s1"))
    spec = BatchSpec(preset="s1", source=Source(type="json", data='[{"title":"x"}]'))
    box.store.add_schedule("sched1", spec.model_dump(mode="json"), "*/5 * * * *")
    box.store.add_schedule("sched2", spec.model_dump(mode="json"), "1 1 1 1 *")
    box.store.add_schedule("sched3", {"preset": "gone", "source": {"type": "csv", "data": "a"}}, "* * * * *")
    sch = Scheduler(box)
    t = datetime(2025, 1, 1, 10, 5, 42, tzinfo=UTC)
    started = sch.tick(t)
    assert len(started) == 1
    assert sch.tick(t) == []  # same minute: not repeated
    await box.jobs.wait_all()
    assert box.jobs.get(started[0])["status"] == "done"
    assert len(sch.tick(datetime(2025, 1, 1, 10, 10, tzinfo=UTC))) == 1
    await box.jobs.wait_all()
    assert box.store.delete_schedule("sched1") and not box.store.delete_schedule("sched1")


# ---------------------------------------------------------------- backup
async def test_backup_prune_restore(box: Container, settings: Settings, tmp_path: Path) -> None:
    box.service.create_preset(simple_def("keep-me"))
    b = make_backup(settings, box.store)
    assert b.exists() and b.suffix == ".gz"
    for i in range(4):
        (settings.backups_dir / f"studio-2000010{i}T000000Z.tar.gz").write_bytes(b"x")
    removed = prune(settings.backups_dir, 2)
    assert len(removed) == 3 and len(list(settings.backups_dir.glob("studio-*.tar.gz"))) == 2
    target = tmp_path / "restored"
    restore(b, target)
    from app.storage.db import Store

    assert Store(target / "studio.db").get_preset("keep-me")["name"] == "keep-me"
    _ = (os, time, make_settings, fake_resolver)

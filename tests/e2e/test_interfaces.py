"""End to end: REST, MCP (Streamable HTTP + stdio) and the CLI must produce the same images."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamablehttp_client

from app.api.main import create_app
from app.core.config import ROOT, Settings
from tests.conftest import KEY, code_story_def, make_settings

pytestmark = pytest.mark.browser

VARS = {
    "title": "Same pixels everywhere",
    "code": "def add(a, b):\n    return a + b\n\nprint(add(1, 2))\n",
}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class Live:
    def __init__(self, settings: Settings, port: int) -> None:
        self.settings, self.port = settings, port
        self.url = f"http://127.0.0.1:{port}"
        app = create_app(settings=settings)
        self.server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", log_config=None)
        )
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self) -> Live:
        self.thread.start()
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                if httpx.get(self.url + "/health", timeout=1).json().get("status") == "ok":
                    return self
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
        raise RuntimeError("server did not start")

    def __exit__(self, *exc: object) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=15)


@pytest.fixture(scope="module")
def live(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Live]:
    tmp = tmp_path_factory.mktemp("e2e")
    s = make_settings(tmp, rate_limit_per_min=1000)
    with Live(s, free_port()) as lv:
        r = httpx.post(
            lv.url + "/v1/presets",
            json=code_story_def(),
            headers={"Authorization": f"Bearer {KEY}"},
            timeout=30,
        )
        # seeded on start-up from presets/, so a 409 here is expected and fine
        assert r.status_code in (201, 409)
        yield lv


def env_for(settings: Settings) -> dict[str, str]:
    env = dict(os.environ)
    env.update({"STUDIO_DATA_DIR": str(settings.data_dir), "STUDIO_API_KEYS": KEY, "PYTHONPATH": str(ROOT)})
    return env


async def test_rest_mcp_and_cli_produce_the_same_image(live: Live, tmp_path: Path) -> None:
    # REST
    r = httpx.post(
        live.url + "/v1/render/code-story",
        json={"variables": VARS},
        headers={"Authorization": f"Bearer {KEY}"},
        timeout=60,
    )
    assert r.status_code == 200
    rest_sha = hashlib.sha256(r.content).hexdigest()

    # MCP over authenticated Streamable HTTP
    headers = {"Authorization": f"Bearer {KEY}"}
    async with streamablehttp_client(live.url + "/mcp", headers=headers) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = {t.name for t in (await session.list_tools()).tools}
            assert {"list_presets", "get_preset_schema", "create_preset", "render_image"} <= tools
            listed = await session.call_tool("list_presets", {})
            assert "code-story" in json.dumps([c.model_dump() for c in listed.content])
            schema = await session.call_tool("get_preset_schema", {"name": "code-story"})
            assert schema.structuredContent is not None
            props = schema.structuredContent["variables_schema"]["properties"]
            assert sorted(props) == ["code", "title"]
            assert props["title"]["default"] == "Ship small, ship often"  # variables with defaults are not required
            assert schema.structuredContent["variables_schema"]["required"] == []
            img = await session.call_tool("render_image", {"name": "code-story", "variables": VARS})
            assert not img.isError
            mcp_bytes = base64.b64decode(img.content[0].data)  # type: ignore[union-attr]
            bad = await session.call_tool("render_image", {"name": "code-story", "variables": {"nope": 1}})
            assert bad.isError
            err = bad.content[0].text  # type: ignore[union-attr]
            assert "variables.nope" in err
            created = await session.call_tool(
                "create_preset",
                {
                    "definition": {
                        "name": "from-mcp",
                        "canvas": {"width": 1080, "height": 1080, "background": "#123456"},
                        "layers": [{"type": "shape", "box": [100, 100, 400, 400], "fill": "#ffffff"}],
                    }
                },
            )
            assert not created.isError
    assert hashlib.sha256(mcp_bytes).hexdigest() == rest_sha

    # CLI (separate process, same data dir)
    out = tmp_path / "cli.png"
    cmd = [
        sys.executable,
        "-m",
        "app.cli.main",
        "render",
        "code-story",
        "-v",
        f"title={VARS['title']}",
        "-v",
        f"code={VARS['code']}",
        "-o",
        str(out),
    ]
    done = subprocess.run(cmd, env=env_for(live.settings), capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 0, done.stderr
    assert hashlib.sha256(out.read_bytes()).hexdigest() == rest_sha
    assert rest_sha in done.stdout


async def test_mcp_http_requires_a_valid_key(live: Live) -> None:
    for headers in ({}, {"Authorization": "Bearer nope"}):
        r = httpx.post(live.url + "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers=headers)
        assert r.status_code == 401 and r.json()["code"] == "unauthorized"
        assert "Bearer" in r.headers["www-authenticate"]
    ok = httpx.post(
        live.url + "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers={"Authorization": f"Bearer {KEY}", "Accept": "application/json, text/event-stream"},
    )
    assert ok.status_code == 200


async def test_mcp_stdio_matches_rest(live: Live, tmp_path: Path) -> None:
    r = httpx.post(
        live.url + "/v1/render/code-story",
        json={"variables": VARS},
        headers={"Authorization": f"Bearer {KEY}"},
        timeout=60,
    )
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "app.cli.main", "mcp-stdio"], env=env_for(live.settings)
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        res = await session.call_tool("render_image", {"name": "code-story", "variables": VARS})
        data = base64.b64decode(res.content[0].data)  # type: ignore[union-attr]
    assert hashlib.sha256(data).hexdigest() == hashlib.sha256(r.content).hexdigest()


def run_cli(settings: Settings, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "app.cli.main", *args],
        env=env_for(settings),
        capture_output=True,
        text=True,
        timeout=120,
        cwd=cwd,
        check=False,
    )


def test_cli_preset_management_and_errors(tmp_path: Path) -> None:
    s = make_settings(tmp_path / "cli")
    d = {
        "name": "cli-p",
        "canvas": {"width": 1080, "height": 1080, "background": "#222"},
        "variables": {"t": {"type": "string", "required": True}},
        "layers": [{"type": "text", "value": "{{t}}", "box": [50, 50, 900, 300], "size": [30, 90]}],
    }
    f = tmp_path / "p.json"
    f.write_text(json.dumps(d))
    assert "created cli-p" in run_cli(s, "presets", "create", str(f)).stdout
    assert "cli-p" in run_cli(s, "presets", "list").stdout
    assert json.loads(run_cli(s, "presets", "show", "cli-p").stdout)["name"] == "cli-p"
    assert "required" in run_cli(s, "presets", "schema", "cli-p").stdout
    assert "created cli-p2" in run_cli(s, "presets", "duplicate", "cli-p", "cli-p2").stdout
    assert "updated cli-p to v2" in run_cli(s, "presets", "update", "cli-p", str(f)).stdout
    exp = tmp_path / "e.yaml"
    run_cli(s, "presets", "export", "cli-p", "--format", "yaml", "-o", str(exp))
    assert "name: cli-p" in exp.read_text()
    missing = run_cli(s, "render", "cli-p", "-o", str(tmp_path / "x.png"))
    assert missing.returncode == 1
    body = json.loads(missing.stderr.strip().splitlines()[-1])
    assert body == {
        "code": "validation_error",
        "message": "missing required variable 't'",
        "field": "variables.t",
    }
    out = tmp_path / "o.jpg"
    ok = run_cli(s, "render", "cli-p", "-v", "t=Hello", "-o", str(out), "--size", "1600x900")
    assert ok.returncode == 0 and out.read_bytes()[:2] == b"\xff\xd8"
    csv = tmp_path / "rows.csv"
    csv.write_text("t\nA\nB\n")
    z = tmp_path / "b.zip"
    assert "2 files, 0 failed" in run_cli(s, "batch", "cli-p", str(csv), "-o", str(z)).stdout
    assert z.exists()
    assert "deleted cli-p2" in run_cli(s, "presets", "delete", "cli-p2").stdout
    key = run_cli(s, "keys", "create", "ci").stdout.strip()
    assert key.startswith("sk_")
    assert "ci" in run_cli(s, "keys", "list").stdout
    assert "revoked" in run_cli(s, "keys", "revoke", "1").stdout
    assert "Inter" in run_cli(s, "fonts", "list").stdout
    assert run_cli(s, "backup").stdout.strip().endswith(".tar.gz")
    assert "properties" in run_cli(s, "schema").stdout
    imp = run_cli(s, "presets", "import", str(f), "--name", "cli-import")
    assert "imported cli-import" in imp.stdout


_ = Any

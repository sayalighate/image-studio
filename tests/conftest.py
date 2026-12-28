from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio

from app.api.main import create_app
from app.core.config import ROOT, Settings
from app.core.container import Container

KEY = "test-key-123"
AUTH = {"Authorization": f"Bearer {KEY}"}
PUBLIC_IP = ["93.184.216.34"]


def fake_resolver(host: str, port: int) -> list[str]:
    table = {
        "evil.example": ["10.0.0.5"],
        "images.example": PUBLIC_IP,
        "hooks.example": PUBLIC_IP,
        "feeds.example": PUBLIC_IP,
        "api.figma.com": PUBLIC_IP,
    }
    if host not in table:
        raise OSError("no such host")
    return table[host]


def make_settings(tmp_path: Path, **over: Any) -> Settings:
    base: dict[str, Any] = {
        "data_dir": tmp_path / "data",
        "api_keys": KEY,
        "allowed_image_hosts": "images.example,evil.example",
        "allowed_rss_hosts": "feeds.example",
        "allowed_webhook_hosts": "hooks.example",
        "figma_token": "figd_test",
        "webhook_secret": "whsec",
        "scheduler_enabled": False,
    }
    base.update(over)
    return Settings(**base)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest_asyncio.fixture
async def box(settings: Settings) -> AsyncIterator[Container]:
    c = Container(settings, resolver=fake_resolver)
    await c.start(seed=False)
    yield c
    await c.stop()


@pytest_asyncio.fixture
async def client(box: Container) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(container=box)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", headers=AUTH) as c:
        yield c


def code_story_def() -> dict[str, Any]:
    return json.loads((ROOT / "presets" / "code-story.json").read_text(encoding="utf-8"))


def simple_def(name: str = "simple", **over: Any) -> dict[str, Any]:
    d: dict[str, Any] = {
        "name": name,
        "version": 1,
        "canvas": {"width": 1080, "height": 1080, "background": "#102030"},
        "variables": {"title": {"type": "string", "required": True, "max": 80}},
        "layers": [
            {
                "type": "text",
                "value": "{{title}}",
                "box": [60, 60, 960, 300],
                "size": [30, 120],
                "weight": 700,
                "color": "#ffffff",
                "align": "center",
                "valign": "middle",
            },
        ],
    }
    d.update(over)
    return d

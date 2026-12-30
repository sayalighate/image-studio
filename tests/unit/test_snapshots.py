"""Visual snapshot tests.

Baselines live in tests/snapshots/<platform>/ because Chromium text rasterisation differs per OS.
Create or refresh them with:  UPDATE_SNAPSHOTS=1 pytest tests/unit/test_snapshots.py
Without a baseline for the current platform a test is skipped, not passed silently.
"""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageChops

from app.core.config import ROOT
from app.core.container import Container
from tests.conftest import code_story_def
from tests.unit.test_render import KITCHEN, png_data_uri

pytestmark = pytest.mark.browser

SNAP_DIR = Path(__file__).resolve().parents[1] / "snapshots" / sys.platform
MAX_DIFF_RATIO = 0.002  # at most 0.2% of pixels may differ
CHANNEL_TOLERANCE = 8


def compare(name: str, data: bytes) -> None:
    path = SNAP_DIR / f"{name}.png"
    if os.environ.get("UPDATE_SNAPSHOTS") == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return
    if not path.exists():
        pytest.skip(f"no baseline for platform '{sys.platform}': {path.name} (run with UPDATE_SNAPSHOTS=1)")
    a = Image.open(path).convert("RGB")
    b = Image.open(io.BytesIO(data)).convert("RGB")
    assert a.size == b.size, f"size changed: {a.size} -> {b.size}"
    diff = ImageChops.difference(a, b).convert("L").point(lambda v: 255 if v > CHANNEL_TOLERANCE else 0)
    changed = sum(1 for v in diff.tobytes() if v)
    ratio = changed / (a.size[0] * a.size[1])
    assert ratio <= MAX_DIFF_RATIO, f"{name}: {ratio:.4%} of pixels differ (limit {MAX_DIFF_RATIO:.2%})"


def example(name: str) -> dict[str, Any]:
    return json.loads((ROOT / "presets" / f"{name}.json").read_text(encoding="utf-8"))  # type: ignore[no-any-return]


CASES: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
    "example-aurora-quote": (example("aurora-quote"), {}),
    "example-synthwave-story": (example("synthwave-story"), {}),
    "example-neo-brutalist": (example("neo-brutalist-announcement"), {}),
    "code-story": (
        code_story_def(),
        {
            "title": "Snapshot title",
            "code": "def add(a, b):\n    return a + b\n\nprint(add(1, 2))\n",
        },
    ),
    "kitchen-sink": (KITCHEN, {"photo": png_data_uri("#3366ff", (300, 200))}),
    "text-autofit": (
        {
            "name": "fit",
            "canvas": {"width": 1080, "height": 1350, "background": "#111827"},
            "layers": [
                {
                    "type": "text",
                    "value": "Auto-fit shrinks long headlines until they fit the box",
                    "box": [80, 100, 920, 400],
                    "size": [30, 140],
                    "weight": 800,
                    "color": "#fff",
                    "align": "center",
                    "valign": "middle",
                }
            ],
        },
        {},
    ),
    "diff-frame": (
        {
            "name": "diff",
            "canvas": {"width": 1080, "height": 1080, "background": "#0b1020"},
            "layers": [
                {
                    "type": "code",
                    "value": "-old = 1\n+new = 2\n keep = 3\n",
                    "box": [60, 100, 960, 360],
                    "frame": "macos",
                    "title": "diff.py",
                    "diff": True,
                    "highlight_lines": [3],
                    "language": "python",
                    "theme": "dracula",
                }
            ],
        },
        {},
    ),
}


@pytest.mark.parametrize("name", list(CASES))
async def test_snapshot(box: Container, name: str) -> None:
    definition, values = CASES[name]
    preset = box.service.create_preset({**definition, "name": name.replace("_", "-")})
    res = await box.service.render(preset, values)
    compare(name, res.data)

"""Helpers shared by importers."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.core.models import ALLOWED_SIZES, NAME_RE

SaveAsset = Callable[[bytes, str], str]  # (data, filename) -> asset id
DEFAULT_FONT = "Inter"


@dataclass(frozen=True)
class Fit:
    width: int
    height: int
    scale: float
    ox: float
    oy: float

    def box(self, x: float, y: float, w: float, h: float) -> tuple[int, int, int, int]:
        return (
            round(x * self.scale + self.ox),
            round(y * self.scale + self.oy),
            max(1, round(w * self.scale)),
            max(1, round(h * self.scale)),
        )


def fit_canvas(src_w: float, src_h: float) -> Fit:
    """Pick the allowed canvas closest in aspect ratio and fit the source inside it."""
    if src_w <= 0 or src_h <= 0:
        src_w, src_h = 1080, 1080
    ratio = src_w / src_h
    cw, ch = min(ALLOWED_SIZES, key=lambda s: (abs(s[0] / s[1] - ratio), s))
    scale = min(cw / src_w, ch / src_h)
    return Fit(cw, ch, scale, (cw - src_w * scale) / 2, (ch - src_h * scale) / 2)


def slug(name: str, fallback: str = "imported") -> str:
    s = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-_")[:60]
    return s if NAME_RE.match(s or "") else fallback


def hex_color(r: float, g: float, b: float, a: float = 1.0) -> str:
    """Floats 0..1 to #rrggbb or rgba()."""
    rr, gg, bb = (max(0, min(255, round(v * 255))) for v in (r, g, b))
    if a >= 0.999:
        return f"#{rr:02x}{gg:02x}{bb:02x}"
    return f"rgba({rr},{gg},{bb},{round(a, 3)})"


def base_preset(name: str, fit: Fit, layers: list[dict[str, Any]], description: str) -> dict[str, Any]:
    return {
        "name": name,
        "version": 1,
        "description": description,
        "canvas": {"width": fit.width, "height": fit.height, "background": "#ffffff"},
        "layers": layers,
    }

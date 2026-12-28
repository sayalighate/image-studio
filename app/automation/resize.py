"""Magic resize: re-lay a preset out on another allowed canvas size."""

from __future__ import annotations

from typing import Any

from app.core.errors import ValidationFailed
from app.core.models import ALLOWED_SIZES, CodeLayer, Preset, TextLayer


def parse_size(spec: str) -> tuple[int, int]:
    try:
        w, h = (int(p) for p in spec.lower().split("x"))
    except ValueError as e:
        raise ValidationFailed("size must look like 1080x1350", "size") from e
    if (w, h) not in ALLOWED_SIZES:
        allowed = ", ".join(f"{a}x{b}" for a, b in sorted(ALLOWED_SIZES))
        raise ValidationFailed(f"size must be one of: {allowed}", "size")
    return w, h


def resize_preset(preset: Preset, width: int, height: int) -> Preset:
    """Scale boxes per axis and type sizes by the smaller axis factor."""
    ow, oh = preset.canvas.width, preset.canvas.height
    if (ow, oh) == (width, height):
        return preset
    sx, sy = width / ow, height / oh
    s = min(sx, sy)
    layers: list[Any] = []
    for layer in preset.layers:
        x, y, w, h = layer.box
        update: dict[str, Any] = {"box": (round(x * sx), round(y * sy), max(1, round(w * sx)), max(1, round(h * sy)))}
        if layer.type == "background":
            update["box"] = layer.box
        if isinstance(layer, TextLayer):
            size = layer.size
            if isinstance(size, int):
                update["size"] = max(6, round(size * s))
            else:
                update["size"] = (max(6, round(size[0] * s)), max(6, round(size[1] * s)))
        elif isinstance(layer, CodeLayer):
            update["font_size"] = max(8, round(layer.font_size * s))
            update["padding"] = max(0, round(layer.padding * s))
        layers.append(layer.model_copy(update=update))
    sz = preset.safe_zone
    if sz:
        sz = sz.model_copy(
            update={
                "left": round(sz.left * sx),
                "right": round(sz.right * sx),
                "top": round(sz.top * sy),
                "bottom": round(sz.bottom * sy),
            }
        )
    canvas = preset.canvas.model_copy(update={"width": width, "height": height})
    return preset.model_copy(update={"canvas": canvas, "layers": layers, "safe_zone": sz})

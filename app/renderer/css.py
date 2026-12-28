"""CSS value builders. Every user-controlled value is validated before it reaches a style."""

from __future__ import annotations

import re

from app.core.errors import ValidationFailed
from app.core.models import Fill, Filters, Gradient, Mask, Outline, Shadow

_HEX = re.compile(r"^#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_FUNC = re.compile(r"^(?:rgb|rgba|hsl|hsla)\(\s*[0-9.,%\s/]+\)$")
_NAMED = re.compile(r"^[a-zA-Z]{3,24}$")


def num(v: float | int) -> str:
    return f"{float(v):.4f}".rstrip("0").rstrip(".") or "0"


def color(value: str, field: str | None = None) -> str:
    v = value.strip()
    if _HEX.match(v) or _FUNC.match(v) or _NAMED.match(v):
        return v
    raise ValidationFailed(f"invalid color {value!r}", field, code="invalid_color")


def fill(value: Fill, field: str | None = None) -> str:
    """CSS `background` value for a color or gradient."""
    if isinstance(value, str):
        return color(value, field)
    stops = ", ".join(f"{color(s.color, field)} {num(s.at * 100)}%" for s in value.stops)
    if value.kind == "radial":
        return f"radial-gradient(circle at center, {stops})"
    return f"linear-gradient({num(value.angle)}deg, {stops})"


def solid_color(value: Fill, field: str | None = None) -> str:
    if isinstance(value, Gradient):
        return color(value.stops[0].color, field)
    return color(value, field)


def filters(f: Filters | None) -> str:
    if f is None:
        return ""
    parts = []
    if f.blur:
        parts.append(f"blur({num(f.blur)}px)")
    if f.brightness != 1:
        parts.append(f"brightness({num(f.brightness)})")
    if f.contrast != 1:
        parts.append(f"contrast({num(f.contrast)})")
    if f.saturate != 1:
        parts.append(f"saturate({num(f.saturate)})")
    if f.grayscale:
        parts.append(f"grayscale({num(f.grayscale)})")
    if f.sepia:
        parts.append(f"sepia({num(f.sepia)})")
    if f.invert:
        parts.append(f"invert({num(f.invert)})")
    if f.hue_rotate:
        parts.append(f"hue-rotate({num(f.hue_rotate)}deg)")
    return " ".join(parts)


def box_shadow(shadow: Shadow | None, outline: Outline | None, field: str | None) -> str:
    parts = []
    if outline and outline.width:
        parts.append(f"0 0 0 {num(outline.width)}px {color(outline.color, field)}")
    if shadow:
        parts.append(
            f"{num(shadow.x)}px {num(shadow.y)}px {num(shadow.blur)}px "
            f"{num(shadow.spread)}px {color(shadow.color, field)}"
        )
    return ", ".join(parts)


def text_shadow(shadow: Shadow | None, field: str | None) -> str:
    if not shadow:
        return ""
    return f"{num(shadow.x)}px {num(shadow.y)}px {num(shadow.blur)}px {color(shadow.color, field)}"


def mask_css(mask: Mask | None) -> str:
    if mask is None:
        return ""
    if mask.shape == "rounded":
        return f"border-radius:{num(mask.radius)}px;overflow:hidden;"
    if mask.shape in {"circle", "ellipse"}:
        return "border-radius:50%;overflow:hidden;"
    direction = "to bottom" if mask.shape == "fade_bottom" else "to top"
    grad = f"linear-gradient({direction}, #000 55%, transparent 100%)"
    return f"-webkit-mask-image:{grad};mask-image:{grad};"

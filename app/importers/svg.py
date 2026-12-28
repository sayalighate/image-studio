"""SVG importer: sanitise first, then map shapes, text and images to preset layers."""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from typing import Any

from defusedxml import ElementTree as DET

from app.core.svg import sanitize_svg
from app.importers.common import DEFAULT_FONT, Fit, base_preset, fit_canvas, slug
from app.importers.report import ImportReport, ImportResult

_NUM = re.compile(r"^\s*(-?\d*\.?\d+(?:[eE][-+]?\d+)?)\s*(px)?\s*$")
_TRANSLATE = re.compile(r"^\s*translate\(\s*(-?[\d.]+)[ ,]*(-?[\d.]+)?\s*\)\s*$")
_URL = re.compile(r"url\(\s*#([\w\-]+)\s*\)")
HANDLED = {"svg", "g", "defs", "rect", "circle", "ellipse", "line", "path", "text", "tspan",
           "image", "lineargradient", "radialgradient", "stop", "title", "desc"}  # fmt: skip


def _tag(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1].lower()


class _Ctx:
    def __init__(self, fit: Fit, vw: float, vh: float, grads: dict[str, ET.Element], rep: ImportReport):
        self.fit, self.vw, self.vh, self.grads, self.report = fit, vw, vh, grads, rep
        self.layers: list[dict[str, Any]] = []


def _f(el: ET.Element, attr: str, default: float = 0.0, rep: ImportReport | None = None) -> float:
    v = el.get(attr)
    if v is None:
        return default
    m = _NUM.match(v)
    if not m:
        if rep:
            rep.unsupported(f"unit or expression in {attr}={v!r}")
        return default
    return float(m.group(1))


def _style(el: ET.Element) -> dict[str, str]:
    out = dict(el.attrib)
    for part in (el.get("style") or "").split(";"):
        if ":" in part:
            k, _, v = part.partition(":")
            out[k.strip()] = v.strip()
    return out


def _gradient(ctx: _Ctx, gid: str) -> dict[str, Any] | None:
    g = ctx.grads.get(gid)
    if g is None:
        ctx.report.unsupported(f"gradient #{gid} not found")
        return None
    stops = []
    for s in g:
        if _tag(s) != "stop":
            continue
        st = _style(s)
        off = st.get("offset", "0").strip()
        at = float(off[:-1]) / 100 if off.endswith("%") else float(off or 0)
        color = st.get("stop-color", "#000000")
        stops.append({"color": color, "at": max(0.0, min(1.0, at))})
    if len(stops) < 2:
        ctx.report.unsupported(f"gradient #{gid} needs at least two stops")
        return None
    if _tag(g) == "radialgradient":
        return {"kind": "radial", "stops": stops}
    x1, y1 = _f(g, "x1", 0), _f(g, "y1", 0)
    x2, y2 = _f(g, "x2", 1), _f(g, "y2", 0)
    angle = math.degrees(math.atan2(x2 - x1, -(y2 - y1))) % 360
    return {"kind": "linear", "angle": round(angle, 2), "stops": stops}


def _fill(ctx: _Ctx, st: dict[str, str]) -> Any:
    v = st.get("fill", "#000000")
    if v == "none":
        return None
    m = _URL.search(v)
    if m:
        return _gradient(ctx, m.group(1)) or "#000000"
    if "(" in v and not v.startswith(("rgb", "hsl")):
        ctx.report.unsupported(f"fill value {v!r}")
        return "#000000"
    return v


def _common(ctx: _Ctx, st: dict[str, str], layer: dict[str, Any]) -> dict[str, Any]:
    op = float(st.get("opacity", 1)) * float(st.get("fill-opacity", 1))
    if op != 1:
        layer["opacity"] = round(max(0.0, min(1.0, op)), 3)
    for k in ("filter", "mask", "clip-path", "marker-start", "marker-end", "stroke-dasharray"):
        if k in st and st[k] not in {"none", ""}:
            ctx.report.unsupported(f"{k} attribute")
    return layer


def _shape(ctx: _Ctx, el: ET.Element, dx: float, dy: float) -> None:
    tag = _tag(el)
    st = _style(el)
    rep = ctx.report
    fit = ctx.fit
    layer: dict[str, Any]
    if tag == "rect":
        x, y = _f(el, "x", rep=rep) + dx, _f(el, "y", rep=rep) + dy
        w, h = _f(el, "width", rep=rep), _f(el, "height", rep=rep)
        layer = {"type": "shape", "kind": "rect", "box": fit.box(x, y, w, h),
                 "radius": round(_f(el, "rx", rep=rep) * fit.scale, 2)}  # fmt: skip
    elif tag in {"circle", "ellipse"}:
        cx, cy = _f(el, "cx", rep=rep) + dx, _f(el, "cy", rep=rep) + dy
        rx = _f(el, "r" if tag == "circle" else "rx", rep=rep)
        ry = rx if tag == "circle" else _f(el, "ry", rep=rep)
        layer = {
            "type": "shape",
            "kind": "ellipse",
            "box": fit.box(cx - rx, cy - ry, 2 * rx, 2 * ry),
        }
    elif tag == "line":
        x1, y1 = _f(el, "x1") + dx, _f(el, "y1") + dy
        x2, y2 = _f(el, "x2") + dx, _f(el, "y2") + dy
        if abs(y1 - y2) > 1e-6:
            rep.unsupported("non-horizontal <line> (drawn as horizontal)")
        sw = float(st.get("stroke-width", 1))
        layer = {"type": "shape", "kind": "line",
                 "box": fit.box(min(x1, x2), min(y1, y2) - sw, abs(x2 - x1), 2 * sw),
                 "fill": st.get("stroke", "#000000"),
                 "outline": {"width": round(sw * fit.scale, 2), "color": st.get("stroke", "#000")}}  # fmt: skip
        ctx.layers.append(_common(ctx, st, layer))
        rep.converted += 1
        return
    else:  # path
        d = el.get("d", "")
        if dx or dy:
            rep.unsupported("translate() applied to <path> is ignored")
        layer = {"type": "shape", "kind": "path", "d": d,
                 "box": fit.box(0, 0, ctx.vw, ctx.vh), "viewbox": [0, 0, ctx.vw, ctx.vh]}  # fmt: skip
        if st.get("stroke", "none") != "none":
            rep.unsupported("stroke on <path>")
    f = _fill(ctx, st)
    layer["fill"] = f if f is not None else "rgba(0,0,0,0)"
    if tag in {"rect", "circle", "ellipse"} and st.get("stroke", "none") not in {"none", ""}:
        layer["outline"] = {"width": round(float(st.get("stroke-width", 1)) * fit.scale, 2),
                            "color": st["stroke"]}  # fmt: skip
    ctx.layers.append(_common(ctx, st, layer))
    rep.converted += 1


def _text(ctx: _Ctx, el: ET.Element, dx: float, dy: float, known_fonts: set[str]) -> None:
    st = _style(el)
    value = "".join(el.itertext()).strip()
    if not value:
        return
    fit = ctx.fit
    m = _NUM.match(st.get("font-size", "16"))
    size = float(m.group(1)) if m else 16.0
    x, y = _f(el, "x") + dx, _f(el, "y") + dy
    family = st.get("font-family", "").split(",")[0].strip().strip("'\"")
    font = DEFAULT_FONT
    if family in known_fonts:
        font = family
    elif family:
        ctx.report.unsupported(f"font '{family}' is not installed (used {DEFAULT_FONT})")
    anchor = st.get("text-anchor", "start")
    width = max(len(value) * size * 0.6, size)
    left = {"start": x, "middle": x - width / 2, "end": x - width}[anchor]
    layer = {
        "type": "text", "value": value, "font": font,
        "box": fit.box(left, y - size, width * 1.15, size * 1.4),
        "size": max(6, round(size * fit.scale)), "color": st.get("fill", "#000000"),
        "align": {"start": "left", "middle": "center", "end": "right"}[anchor],
        "weight": 700 if st.get("font-weight") in {"bold", "700", "800", "900"} else 400,
    }  # fmt: skip
    if "dy" in st or len(list(el)) > 1:
        ctx.report.unsupported("per-glyph positioning (dx/dy/tspan)")
    ctx.layers.append(_common(ctx, st, layer))
    ctx.report.converted += 1


def _image(ctx: _Ctx, el: ET.Element, dx: float, dy: float) -> None:
    href = el.get("{http://www.w3.org/1999/xlink}href") or el.get("href") or ""
    if not href.startswith("data:image/"):
        ctx.report.unsupported("<image> without embedded data")
        return
    x, y = _f(el, "x") + dx, _f(el, "y") + dy
    layer = {"type": "image", "src": href,
             "box": ctx.fit.box(x, y, _f(el, "width", ctx.vw), _f(el, "height", ctx.vh))}  # fmt: skip
    ctx.layers.append(_common(ctx, _style(el), layer))
    ctx.report.converted += 1


def _walk(ctx: _Ctx, el: ET.Element, dx: float, dy: float, fonts: set[str]) -> None:
    for child in el:
        tag = _tag(child)
        cdx, cdy = dx, dy
        tr = child.get("transform")
        if tr:
            m = _TRANSLATE.match(tr)
            if m:
                cdx += float(m.group(1))
                cdy += float(m.group(2) or 0)
            else:
                ctx.report.unsupported(f"transform {tr.split('(')[0].strip()}")
        if tag == "g":
            _walk(ctx, child, cdx, cdy, fonts)
        elif tag in {"rect", "circle", "ellipse", "line", "path"}:
            _shape(ctx, child, cdx, cdy)
        elif tag == "text":
            _text(ctx, child, cdx, cdy, fonts)
        elif tag == "image":
            _image(ctx, child, cdx, cdy)
        elif tag not in HANDLED:
            ctx.report.unsupported(f"element <{tag}>")


def import_svg(data: bytes, name: str, known_fonts: set[str] | None = None) -> ImportResult:
    clean = sanitize_svg(data)
    report = ImportReport()
    for item in clean.removed:
        report.unsupported(f"removed for safety: {item}")
    root = DET.fromstring(clean.svg)
    vb = root.get("viewBox")
    if vb:
        parts = [float(p) for p in re.split(r"[ ,]+", vb.strip())]
        vw, vh = parts[2], parts[3]
    else:
        vw, vh = _f(root, "width", 1080), _f(root, "height", 1080)
    fit = fit_canvas(vw, vh)
    grads = {el.get("id", ""): el for el in root.iter() if _tag(el) in {"lineargradient", "radialgradient"}}
    ctx = _Ctx(fit, vw, vh, grads, report)
    _walk(ctx, root, 0.0, 0.0, known_fonts or {DEFAULT_FONT})
    if not ctx.layers:
        report.unsupported("no drawable elements found")
        ctx.layers.append({"type": "shape", "kind": "rect", "box": [0, 0, fit.width, fit.height],
                           "fill": "#ffffff"})  # fmt: skip
    preset = base_preset(slug(name), fit, ctx.layers, "Imported from SVG")
    return ImportResult(preset, report)

"""Figma importer: fetch nodes through the REST API (host allowlisted) and map them."""

from __future__ import annotations

import json
import math
import re
from typing import Any

import httpx

from app.core.config import Settings
from app.core.errors import NotFoundError, ValidationFailed
from app.core.security import Resolver, default_resolver, safe_fetch
from app.importers.common import DEFAULT_FONT, Fit, base_preset, fit_canvas, hex_color, slug
from app.importers.report import ImportReport, ImportResult

_KEY = re.compile(r"^[A-Za-z0-9]{10,64}$")
_NODE = re.compile(r"^[0-9A-Za-z:;_\-]{1,64}$")
CONTAINERS = {"FRAME", "GROUP", "COMPONENT", "INSTANCE", "SECTION"}


def _color(c: dict[str, Any], opacity: float = 1.0) -> str:
    return hex_color(c["r"], c["g"], c["b"], float(c.get("a", 1.0)) * opacity)


def _fill(paints: list[dict[str, Any]], report: ImportReport, where: str) -> Any:
    visible = [p for p in paints or [] if p.get("visible", True)]
    if not visible:
        return None
    if len(visible) > 1:
        report.unsupported(f"multiple fills on {where} (first used)")
    p = visible[0]
    t = p.get("type")
    if t == "SOLID":
        return _color(p["color"], float(p.get("opacity", 1.0)))
    if t in {"GRADIENT_LINEAR", "GRADIENT_RADIAL"}:
        stops = [{"color": _color(s["color"]), "at": round(float(s["position"]), 4)}
                 for s in p.get("gradientStops", [])]  # fmt: skip
        if len(stops) < 2:
            return None
        if t == "GRADIENT_RADIAL":
            return {"kind": "radial", "stops": stops}
        h = p.get("gradientHandlePositions") or [{"x": 0, "y": 0}, {"x": 1, "y": 0}]
        dx, dy = h[1]["x"] - h[0]["x"], h[1]["y"] - h[0]["y"]
        return {"kind": "linear", "angle": round(math.degrees(math.atan2(dx, -dy)) % 360, 2),
                "stops": stops}  # fmt: skip
    report.unsupported(f"{t} fill on {where}")
    return None


def _effects(node: dict[str, Any], layer: dict[str, Any], report: ImportReport) -> None:
    for e in node.get("effects", []):
        if not e.get("visible", True):
            continue
        if e.get("type") == "DROP_SHADOW":
            off = e.get("offset", {"x": 0, "y": 0})
            layer["shadow"] = {"x": off["x"], "y": off["y"], "blur": e.get("radius", 8),
                               "color": _color(e["color"])}  # fmt: skip
        else:
            report.unsupported(f"effect {e.get('type')} on '{node.get('name')}'")


def _node(node: dict[str, Any], fit: Fit, origin: tuple[float, float], out: list[dict[str, Any]],
          report: ImportReport, fonts: set[str]) -> None:  # fmt: skip
    if not node.get("visible", True):
        return
    t = node.get("type")
    name = node.get("name", t)
    bb = node.get("absoluteBoundingBox")
    if t in CONTAINERS:
        if node.get("layoutMode") not in (None, "NONE"):
            report.unsupported("auto layout (absolute positions used)")
        for child in node.get("children", []):
            _node(child, fit, origin, out, report, fonts)
        return
    if not bb:
        report.unsupported(f"{t} '{name}' has no bounding box")
        return
    box = fit.box(bb["x"] - origin[0], bb["y"] - origin[1], bb["width"], bb["height"])
    layer: dict[str, Any]
    if t == "TEXT":
        st = node.get("style", {})
        fam = st.get("fontFamily", DEFAULT_FONT)
        if fam not in fonts:
            report.unsupported(f"font '{fam}' is not installed (used {DEFAULT_FONT})")
            fam = DEFAULT_FONT
        size = max(6, round(float(st.get("fontSize", 24)) * fit.scale))
        layer = {
            "type": "text", "value": node.get("characters", ""), "box": box, "font": fam,
            "size": [max(6, size // 2), size], "weight": int(st.get("fontWeight", 400)) // 100 * 100,
            "align": {"LEFT": "left", "CENTER": "center", "RIGHT": "right", "JUSTIFIED": "justify"}
            .get(st.get("textAlignHorizontal", "LEFT"), "left"),
            "valign": {"TOP": "top", "CENTER": "middle", "BOTTOM": "bottom"}
            .get(st.get("textAlignVertical", "TOP"), "top"),
            "color": _fill(node.get("fills", []), report, f"text '{name}'") or "#000000",
        }  # fmt: skip
        if st.get("italic"):
            layer["italic"] = True
    elif t in {"RECTANGLE", "ELLIPSE"}:
        fill = _fill(node.get("fills", []), report, f"{t.lower()} '{name}'")
        layer = {"type": "shape", "kind": "rect" if t == "RECTANGLE" else "ellipse", "box": box,
                 "fill": fill if fill is not None else "rgba(0,0,0,0)"}  # fmt: skip
        if t == "RECTANGLE":
            if "rectangleCornerRadii" in node:
                report.unsupported(f"per-corner radii on '{name}'")
            layer["radius"] = round(float(node.get("cornerRadius", 0)) * fit.scale, 2)
        if node.get("strokes"):
            sc = _fill(node["strokes"], report, f"stroke of '{name}'")
            if isinstance(sc, str):
                layer["outline"] = {"width": round(float(node.get("strokeWeight", 1)) * fit.scale, 2),
                                    "color": sc}  # fmt: skip
    else:
        report.unsupported(f"{t} node '{name}'")
        return
    if "opacity" in node and node["opacity"] != 1:
        layer["opacity"] = round(float(node["opacity"]), 3)
    if node.get("rotation"):
        report.unsupported(f"rotation on '{name}'")
    _effects(node, layer, report)
    out.append(layer)
    report.converted += 1


def convert_figma(doc: dict[str, Any], name: str, known_fonts: set[str] | None = None) -> ImportResult:
    """Convert a /v1/files/:key/nodes response (first node, a frame) to a preset."""
    nodes = doc.get("nodes") or {}
    first = next(iter(nodes.values()), None)
    if not first or "document" not in first:
        raise NotFoundError("Figma node not found in response", "node_id")
    frame = first["document"]
    bb = frame.get("absoluteBoundingBox")
    if not bb:
        raise ValidationFailed("selected Figma node has no bounding box", "node_id")
    fit = fit_canvas(bb["width"], bb["height"])
    report = ImportReport()
    layers: list[dict[str, Any]] = []
    bg = _fill(frame.get("fills", []), report, "frame")
    for child in frame.get("children", []):
        _node(child, fit, (bb["x"], bb["y"]), layers, report, known_fonts or {DEFAULT_FONT})
    if not layers:
        raise ValidationFailed("frame contains no importable layers", "node_id")
    preset = base_preset(slug(name or frame.get("name", "figma")), fit, layers, "Imported from Figma")
    if bg is not None:
        preset["canvas"]["background"] = bg
    return ImportResult(preset, report)


async def import_figma(
    settings: Settings,
    file_key: str,
    node_id: str,
    name: str | None,
    known_fonts: set[str],
    *,
    resolver: Resolver = default_resolver,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ImportResult:
    if not _KEY.match(file_key):
        raise ValidationFailed("invalid Figma file key", "file_key")
    if not _NODE.match(node_id):
        raise ValidationFailed("invalid Figma node id", "node_id")
    if not settings.figma_token:
        raise ValidationFailed("STUDIO_FIGMA_TOKEN is not configured", "figma_token", code="not_configured")
    url = f"https://api.figma.com/v1/files/{file_key}/nodes?ids={node_id}"
    status, body, _ = await safe_fetch(
        url,
        settings.hosts(settings.allowed_figma_hosts),
        max_bytes=settings.max_upload_bytes,
        headers={"X-Figma-Token": settings.figma_token},
        allow_private=settings.allow_private_network,
        resolver=resolver,
        transport=transport,
    )
    if status == 404:
        raise NotFoundError("Figma file or node not found", "file_key")
    if status != 200:
        raise ValidationFailed(f"Figma API returned HTTP {status}", "file_key", code="figma_error")
    try:
        doc = json.loads(body)
    except ValueError as e:
        raise ValidationFailed("Figma API returned invalid JSON", "file_key") from e
    return convert_figma(doc, name or doc.get("name", "figma"), known_fonts)

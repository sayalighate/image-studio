"""PSD importer (psd-tools). Pixel layers become assets, text layers become text layers."""

from __future__ import annotations

import io
from typing import Any

from psd_tools import PSDImage

from app.core.errors import UnsupportedMediaError, ValidationFailed
from app.importers.common import (
    DEFAULT_FONT,
    Fit,
    SaveAsset,
    base_preset,
    fit_canvas,
    hex_color,
    slug,
)
from app.importers.report import ImportReport, ImportResult

MAX_LAYERS = 100


def _text_props(layer: Any, report: ImportReport, known_fonts: set[str]) -> dict[str, Any]:
    """Best-effort read of size, color and font from PSD engine data."""
    props: dict[str, Any] = {"size": 48.0, "color": "#000000", "font": DEFAULT_FONT}
    try:
        sheet = layer.engine_dict["StyleRun"]["RunArray"][0]["StyleSheet"]["StyleSheetData"]
        props["size"] = float(sheet.get("FontSize", 48.0))
        fill = sheet.get("FillColor", {}).get("Values")
        if fill and len(fill) >= 4:
            props["color"] = hex_color(fill[1], fill[2], fill[3])
        idx = int(sheet.get("Font", 0))
        name = str(layer.resource_dict["FontSet"][idx]["Name"]).strip("'\"")
        family = name.split("-")[0]
        if family in known_fonts:
            props["font"] = family
        else:
            report.unsupported(f"font '{name}' is not installed (used {DEFAULT_FONT})")
    except (KeyError, IndexError, AttributeError, TypeError, ValueError):
        report.unsupported("text style details could not be read (defaults used)")
    return props


def _walk(layers: Any) -> Any:
    for layer in layers:
        yield layer
        if layer.is_group():
            yield from _walk(layer)


def import_psd(data: bytes, name: str, save_asset: SaveAsset, known_fonts: set[str] | None = None) -> ImportResult:
    try:
        psd = PSDImage.open(io.BytesIO(data))
    except Exception as e:  # psd-tools raises assorted errors on bad input
        raise UnsupportedMediaError(f"cannot read PSD: {e}") from e
    fit: Fit = fit_canvas(psd.width, psd.height)
    report = ImportReport()
    fonts = known_fonts or {DEFAULT_FONT}
    layers: list[dict[str, Any]] = []
    flattened = False
    for layer in _walk(psd):
        if layer.is_group():
            flattened = True
            continue
        if len(layers) >= MAX_LAYERS:
            report.unsupported(f"more than {MAX_LAYERS} layers (rest skipped)")
            break
        if not layer.is_visible():
            report.unsupported(f"hidden layer '{layer.name}' skipped")
            continue
        left, top, w, h = layer.left, layer.top, layer.width, layer.height
        if w <= 0 or h <= 0:
            continue
        entry: dict[str, Any]
        kind = layer.kind
        if kind == "type":
            p = _text_props(layer, report, fonts)
            size = max(6, round(p["size"] * fit.scale))
            entry = {
                "type": "text", "value": layer.text.replace("\r", "\n").rstrip("\n"),
                "box": fit.box(left, top, w * 1.1, h * 1.2), "font": p["font"],
                "size": [max(6, size // 2), size], "color": p["color"],
            }  # fmt: skip
        else:
            if kind in {"shape", "smartobject", "adjustment", "fill"} or kind not in {"pixel"}:
                report.unsupported(f"{kind} layer '{layer.name}' rasterized or skipped")
            pil = layer.composite()
            if pil is None:
                report.unsupported(f"layer '{layer.name}' has no pixels")
                continue
            buf = io.BytesIO()
            pil.convert("RGBA").save(buf, "PNG")
            asset_id = save_asset(buf.getvalue(), f"{slug(layer.name, 'layer')}.png")
            entry = {"type": "image", "src": f"asset:{asset_id}", "box": fit.box(left, top, w, h),
                     "fit": "fill"}  # fmt: skip
        if layer.opacity != 255:
            entry["opacity"] = round(layer.opacity / 255, 3)
        blend = getattr(layer, "blend_mode", None)
        if blend is not None and getattr(blend, "name", str(blend)).upper() != "NORMAL":
            report.unsupported(f"blend mode {getattr(blend, 'name', blend)} on '{layer.name}'")
        if getattr(layer, "has_effects", lambda: False)():
            report.unsupported(f"layer effects on '{layer.name}'")
        if getattr(layer, "has_mask", lambda: False)():
            report.unsupported(f"layer mask on '{layer.name}'")
        if getattr(layer, "clipping_layer", False):
            report.unsupported(f"clipping on '{layer.name}'")
        layers.append(entry)
        report.converted += 1
    if flattened:
        report.unsupported("layer groups were flattened")
    if not layers:
        pil = psd.composite()
        if pil is None:
            raise ValidationFailed("PSD has no importable layers", "file")
        buf = io.BytesIO()
        pil.convert("RGBA").save(buf, "PNG")
        asset_id = save_asset(buf.getvalue(), f"{slug(name)}.png")
        layers.append({"type": "image", "src": f"asset:{asset_id}",
                       "box": [0, 0, fit.width, fit.height], "fit": "contain"})  # fmt: skip
        report.unsupported("PSD has no layers; the flattened image was imported")
        report.converted += 1
    return ImportResult(base_preset(slug(name), fit, layers, "Imported from PSD"), report)

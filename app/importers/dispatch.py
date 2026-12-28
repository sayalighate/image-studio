"""Pick an importer by file type (extension and magic bytes) and run it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.core.errors import UnsupportedMediaError
from app.core.files import looks_like_svg
from app.importers.common import DEFAULT_FONT, SaveAsset, base_preset, fit_canvas, slug
from app.importers.cube import parse_cube
from app.importers.psd import import_psd
from app.importers.report import ImportResult
from app.importers.svg import import_svg
from app.importers.xmp import import_xmp

SUPPORTED = (".json", ".yaml", ".yml", ".psd", ".svg", ".xmp", ".cube")


def import_binary(
    data: bytes,
    filename: str,
    name: str | None,
    save_asset: SaveAsset,
    known_fonts: set[str] | None = None,
) -> ImportResult:
    """Import PSD, SVG, XMP or CUBE. JSON/YAML presets are handled by the service."""
    ext = Path(filename).suffix.lower()
    base = name or Path(filename).stem
    fonts = known_fonts or {DEFAULT_FONT}
    if ext == ".psd":
        if data[:4] != b"8BPS":
            raise UnsupportedMediaError("file is not a PSD")
        return import_psd(data, base, save_asset, fonts)
    if ext == ".svg":
        if not looks_like_svg(data):
            raise UnsupportedMediaError("file is not an SVG")
        return import_svg(data, base, fonts)
    if ext == ".xmp":
        if b"<" not in data[:64]:
            raise UnsupportedMediaError("file is not XMP")
        return import_xmp(data, base)
    if ext == ".cube":
        lut = parse_cube(data)
        asset_id = save_asset(data, f"{slug(base, 'lut')}.cube")
        fit = fit_canvas(1080, 1080)
        layer: dict[str, Any] = {
            "type": "image", "src": "{{photo}}", "box": [0, 0, fit.width, fit.height],
            "lut": asset_id,
        }  # fmt: skip
        preset = base_preset(slug(name or lut.title, "lut-look"), fit, [layer],
                             f"LUT look: {lut.title}")  # fmt: skip
        preset["variables"] = {"photo": {"type": "image", "required": True}}
        lut.report.converted = 1
        return ImportResult(preset, lut.report)
    raise UnsupportedMediaError(f"unsupported import type '{ext}'. Supported: {', '.join(SUPPORTED)}")

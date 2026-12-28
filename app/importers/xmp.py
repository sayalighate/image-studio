"""XMP importer: map Adobe Camera Raw (crs:) develop settings onto image filters."""

from __future__ import annotations

from typing import Any

from defusedxml import ElementTree as DET
from defusedxml.common import DefusedXmlException

from app.core.errors import ValidationFailed
from app.importers.common import base_preset, fit_canvas, slug
from app.importers.report import ImportReport, ImportResult

CRS = "{http://ns.adobe.com/camera-raw-settings/1.0/}"
IGNORED = {"Version", "ProcessVersion", "WhiteBalance", "HasSettings", "PresetType", "UUID",
           "SupportsAmount", "SupportsColor", "SupportsMonochrome", "SupportsHighDynamicRange",
           "SupportsNormalDynamicRange", "SupportsSceneReferred", "SupportsOutputReferred",
           "CameraProfile", "Group", "Cluster", "SortName", "Name", "PresetName"}  # fmt: skip


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def import_xmp(data: bytes, name: str) -> ImportResult:
    try:
        root = DET.fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (ValueError, DefusedXmlException, Exception) as e:
        raise ValidationFailed(f"invalid XMP: {e}", "file") from e
    settings: dict[str, str] = {}
    for el in root.iter():
        for k, v in el.attrib.items():
            if k.startswith(CRS):
                settings[k[len(CRS) :]] = v
        if el.tag.startswith(CRS) and el.text and el.text.strip():
            settings[el.tag[len(CRS) :]] = el.text.strip()
    if not settings:
        raise ValidationFailed("no Camera Raw (crs:) settings found in XMP", "file")
    report = ImportReport()
    filters: dict[str, Any] = {}

    def num(key: str) -> float | None:
        raw = settings.get(key)
        if raw is None:
            return None
        try:
            return float(raw)
        except ValueError:
            report.unsupported(f"{key}={raw!r} (not a number)")
            return None

    handled: set[str] = set()
    exp = num("Exposure2012")
    if exp is not None:
        handled.add("Exposure2012")
        filters["brightness"] = round(_clamp(2 ** (exp / 2), 0, 5), 4)  # 2 stops -> x2
    con = num("Contrast2012")
    if con is not None:
        handled.add("Contrast2012")
        filters["contrast"] = round(_clamp(1 + con / 200, 0, 5), 4)
    sat = num("Saturation")
    if sat is not None:
        handled.add("Saturation")
        filters["saturate"] = round(_clamp(1 + sat / 100, 0, 5), 4)
    if settings.get("ConvertToGrayscale", "").lower() == "true":
        handled.add("ConvertToGrayscale")
        filters["grayscale"] = 1
    for key in sorted(settings):
        if key in handled or key in IGNORED:
            continue
        report.unsupported(f"crs:{key}")
    report.converted = len(handled)
    fit = fit_canvas(1080, 1080)
    preset_name = slug(settings.get("PresetName") or name, "xmp-look")
    layer: dict[str, Any] = {
        "type": "image",
        "src": "{{photo}}",
        "box": [0, 0, fit.width, fit.height],
    }
    if filters:
        layer["filters"] = filters
    preset = base_preset(preset_name, fit, [layer], "Imported from XMP")
    preset["variables"] = {"photo": {"type": "image", "required": True}}
    return ImportResult(preset, report)

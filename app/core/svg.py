"""SVG sanitizer: whitelist elements and attributes, drop anything active or external."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from defusedxml import ElementTree as DET
from defusedxml.common import DefusedXmlException

from app.core.errors import ValidationFailed

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"

ALLOWED_ELEMENTS = {
    "svg", "g", "defs", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
    "text", "tspan", "lineargradient", "radialgradient", "stop", "clippath", "title", "desc",
    "image", "use", "symbol",
}  # fmt: skip
ALLOWED_ATTRS = {
    "id", "class", "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry", "width",
    "height", "d", "points", "transform", "viewbox", "preserveaspectratio", "fill",
    "fill-opacity", "fill-rule", "stroke", "stroke-width", "stroke-opacity", "stroke-linecap",
    "stroke-linejoin", "stroke-dasharray", "stroke-dashoffset", "opacity", "offset",
    "stop-color", "stop-opacity", "gradientunits", "gradienttransform", "fx", "fy",
    "clip-path", "clip-rule", "font-family", "font-size", "font-weight", "font-style",
    "text-anchor", "dx", "dy", "letter-spacing", "xmlns", "version", "href", "style",
    "spreadmethod", "clippathunits", "display", "visibility",
}  # fmt: skip
_DATA_IMG = re.compile(r"^data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/=\s]+$")
_SAFE_URL_REF = re.compile(r"^url\(\s*#[\w\-]+\s*\)$")
_BAD_STYLE = re.compile(r"(url\s*\(|@import|expression\s*\(|javascript:|behavior)", re.I)
MAX_SVG_BYTES = 5 * 1024 * 1024


@dataclass
class SanitizeResult:
    svg: bytes
    removed: list[str] = field(default_factory=list)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _clean(el: ET.Element, removed: list[str]) -> ET.Element | None:
    name = _local(el.tag).lower()
    if name not in ALLOWED_ELEMENTS:
        removed.append(f"element <{_local(el.tag)}>")
        return None
    out = ET.Element(f"{{{SVG_NS}}}{_local(el.tag)}")
    for key, value in el.attrib.items():
        attr = _local(key).lower()
        if attr.startswith("on") or attr not in ALLOWED_ATTRS:
            removed.append(f"attribute {_local(key)} on <{name}>")
            continue
        if attr == "href":
            if not (value.startswith("#") or _DATA_IMG.match(value)):
                removed.append(f"external reference on <{name}>")
                continue
            out.set(f"{{{XLINK_NS}}}href", value)
            continue
        if attr == "style" and _BAD_STYLE.search(value):
            removed.append(f"unsafe style on <{name}>")
            continue
        unsafe_ref = "url(" in value.lower() and not _SAFE_URL_REF.match(value.strip())
        if attr in {"fill", "stroke", "clip-path"} and unsafe_ref:
            removed.append(f"external url() in {attr} on <{name}>")
            continue
        if attr == "xmlns":
            continue
        out.set(_local(key) if attr != "viewbox" else "viewBox", value)
    if name in {"text", "tspan", "title", "desc"}:
        out.text = el.text
        out.tail = None
    for child in el:
        cleaned = _clean(child, removed)
        if cleaned is not None:
            out.append(cleaned)
            if name in {"text", "tspan"} and child.tail:
                cleaned.tail = child.tail
    return out


def sanitize_svg(data: bytes) -> SanitizeResult:
    if len(data) > MAX_SVG_BYTES:
        raise ValidationFailed("SVG is too large", "file")
    try:
        root = DET.fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (ET.ParseError, DefusedXmlException, ValueError) as e:
        raise ValidationFailed(f"invalid or unsafe SVG: {e}", "file") from e
    if _local(root.tag).lower() != "svg":
        raise ValidationFailed("root element must be <svg>", "file")
    removed: list[str] = []
    cleaned = _clean(root, removed)
    assert cleaned is not None
    ET.register_namespace("", SVG_NS)
    ET.register_namespace("xlink", XLINK_NS)
    return SanitizeResult(ET.tostring(cleaned, encoding="utf-8"), sorted(set(removed)))

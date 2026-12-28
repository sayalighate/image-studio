from __future__ import annotations

import io
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image
from psd_tools import PSDImage

from app.core.errors import NotFoundError, UnsupportedMediaError, ValidationFailed
from app.core.variables import parse_preset
from app.importers import psd as psdmod
from app.importers.common import fit_canvas, slug
from app.importers.cube import parse_cube
from app.importers.dispatch import import_binary
from app.importers.figma import convert_figma
from app.importers.svg import import_svg
from app.importers.xmp import import_xmp

SVG = b"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 1000">
 <defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="0">
   <stop offset="0" stop-color="#f00"/><stop offset="1" stop-color="#00f"/></linearGradient></defs>
 <rect x="0" y="0" width="1000" height="1000" fill="url(#g)"/>
 <g transform="translate(100,100)"><circle cx="50" cy="50" r="40" fill="#0f0" stroke="#000" stroke-width="4"/></g>
 <ellipse cx="500" cy="500" rx="100" ry="50" fill="orange" filter="url(#blur)"/>
 <text x="500" y="300" font-family="Papyrus" font-size="80" text-anchor="middle" fill="#fff">Hello</text>
 <path d="M0 0L100 100Z" fill="#333"/>
 <rect width="10" height="10" transform="rotate(30)" fill="#111"/>
 <script>alert(1)</script>
</svg>"""


def test_fit_canvas_and_slug() -> None:
    f = fit_canvas(500, 500)
    assert (f.width, f.height, f.scale) == (1080, 1080, 2.16)
    assert fit_canvas(1920, 1080).width == 1600
    assert fit_canvas(1080, 1920).height == 1920
    assert fit_canvas(0, 0).width == 1080
    assert slug("My Cool File!") == "my-cool-file"
    assert slug("!!!") == "imported"


def test_svg_import_maps_and_reports() -> None:
    res = import_svg(SVG, "Logo Design", {"Inter"})
    preset = parse_preset(res.preset)  # must be a valid preset
    assert preset.name == "logo-design"
    types = [la.type for la in preset.layers]
    assert types.count("shape") >= 4 and "text" in types
    rep = res.report.to_dict()
    unsupported = " | ".join(rep["unsupported"])
    assert "Papyrus" in unsupported
    assert "filter" in unsupported
    assert "transform rotate" in unsupported
    assert "removed for safety" in unsupported  # script removed
    assert rep["converted"] >= 5
    grad = next(la for la in preset.layers if la.type == "shape" and la.kind == "rect")
    assert grad.fill.kind == "linear"  # type: ignore[union-attr]


def test_svg_import_empty_and_bad() -> None:
    res = import_svg(b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>', "x")
    assert "no drawable elements found" in res.report.unsupported_items
    with pytest.raises(ValidationFailed):
        import_svg(b"<nope/>", "x")


CUBE = 'TITLE "Warm"\nLUT_3D_SIZE 2\n' + "\n".join(f"{r} {g} {b}" for b in (0, 1) for g in (0, 1) for r in (0, 1))


def test_cube_parse_and_errors() -> None:
    lut = parse_cube(CUBE.encode())
    assert lut.size == 2 and len(lut.table) == 24 and lut.title == "Warm"
    for bad, msg in [
        (b"LUT_1D_SIZE 4\n0 0 0", "1D"),
        (b"LUT_3D_SIZE 2\n0 0 0", "expected 8"),
        (b"DOMAIN_MAX 2 2 2\nLUT_3D_SIZE 2", "DOMAIN_MAX"),
        (b"LUT_3D_SIZE 2\n" + b"0 0\n" * 8, "three values"),
        (b"\xff\xfe", "UTF-8"),
        (b"", "LUT_3D_SIZE"),
    ]:
        with pytest.raises(ValidationFailed, match=msg):
            parse_cube(bad)
    odd = parse_cube(("FOO bar\n" + CUBE).encode())
    assert "keyword FOO" in odd.report.unsupported_items


XMP = b"""<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/"
  crs:PresetName="Moody" crs:Exposure2012="+1.00" crs:Contrast2012="40" crs:Saturation="-20"
  crs:Temperature="5500" crs:Clarity2012="+10" crs:ConvertToGrayscale="False"/></rdf:RDF></x:xmpmeta>"""


def test_xmp_import_maps_filters_and_reports() -> None:
    res = import_xmp(XMP, "ignored")
    p = parse_preset(res.preset)
    assert p.name == "moody"
    f = p.layers[0].filters
    assert f is not None and f.brightness == pytest.approx(2**0.5, abs=1e-3)
    assert f.contrast == 1.2 and f.saturate == 0.8
    assert {"crs:Temperature", "crs:Clarity2012"} <= set(res.report.unsupported_items)
    assert p.variables["photo"].type == "image"
    with pytest.raises(ValidationFailed, match="no Camera Raw"):
        import_xmp(b"<a/>", "x")
    with pytest.raises(ValidationFailed, match="invalid XMP"):
        import_xmp(b"<a>", "x")


FIGMA: dict[str, Any] = {
    "nodes": {
        "1:2": {
            "document": {
                "type": "FRAME",
                "name": "Post",
                "absoluteBoundingBox": {"x": 100, "y": 100, "width": 1080, "height": 1350},
                "fills": [{"type": "SOLID", "color": {"r": 0, "g": 0, "b": 0.2, "a": 1}}],
                "children": [
                    {
                        "type": "TEXT",
                        "name": "t",
                        "characters": "Hi there",
                        "absoluteBoundingBox": {"x": 160, "y": 200, "width": 600, "height": 90},
                        "style": {
                            "fontFamily": "Inter",
                            "fontSize": 64,
                            "fontWeight": 700,
                            "textAlignHorizontal": "CENTER",
                        },
                        "fills": [{"type": "SOLID", "color": {"r": 1, "g": 1, "b": 1}}],
                    },
                    {
                        "type": "RECTANGLE",
                        "name": "r",
                        "cornerRadius": 12,
                        "absoluteBoundingBox": {"x": 160, "y": 400, "width": 400, "height": 200},
                        "fills": [
                            {
                                "type": "GRADIENT_LINEAR",
                                "gradientHandlePositions": [{"x": 0, "y": 0}, {"x": 1, "y": 0}],
                                "gradientStops": [
                                    {"position": 0, "color": {"r": 1, "g": 0, "b": 0, "a": 1}},
                                    {"position": 1, "color": {"r": 0, "g": 0, "b": 1, "a": 1}},
                                ],
                            }
                        ],
                        "effects": [
                            {
                                "type": "DROP_SHADOW",
                                "offset": {"x": 0, "y": 4},
                                "radius": 10,
                                "color": {"r": 0, "g": 0, "b": 0, "a": 0.3},
                            },
                            {"type": "LAYER_BLUR", "radius": 4},
                        ],
                        "strokes": [{"type": "SOLID", "color": {"r": 1, "g": 1, "b": 1}}],
                        "strokeWeight": 2,
                    },
                    {
                        "type": "GROUP",
                        "name": "g",
                        "children": [
                            {
                                "type": "ELLIPSE",
                                "name": "e",
                                "absoluteBoundingBox": {
                                    "x": 700,
                                    "y": 400,
                                    "width": 100,
                                    "height": 100,
                                },
                                "fills": [{"type": "IMAGE"}],
                            }
                        ],
                    },
                    {
                        "type": "VECTOR",
                        "name": "v",
                        "absoluteBoundingBox": {"x": 0, "y": 0, "width": 5, "height": 5},
                    },
                    {"type": "TEXT", "name": "hidden", "visible": False, "characters": "x"},
                ],
            }
        }
    }
}


def test_figma_convert() -> None:
    res = convert_figma(FIGMA, "my post", {"Inter"})
    p = parse_preset(res.preset)
    assert (p.canvas.width, p.canvas.height) == (1080, 1350)
    assert p.canvas.background == "#000033"
    assert [la.type for la in p.layers] == ["text", "shape", "shape"]
    assert p.layers[0].box == (60, 100, 600, 90)
    assert p.layers[1].shadow is not None and p.layers[1].outline is not None
    un = " | ".join(res.report.unsupported_items)
    assert "LAYER_BLUR" in un and "IMAGE fill" in un and "VECTOR" in un
    with pytest.raises(NotFoundError):
        convert_figma({"nodes": {}}, "x")


class FakeLayer(SimpleNamespace):
    def is_group(self) -> bool:
        return False

    def is_visible(self) -> bool:
        return self.visible

    def composite(self) -> Image.Image:
        return Image.new("RGBA", (self.width, self.height), "red")

    def has_effects(self) -> bool:
        return True

    def has_mask(self) -> bool:
        return False


def _psd_bytes() -> bytes:
    buf = io.BytesIO()
    PSDImage.frompil(Image.new("RGB", (400, 400), "blue")).save(buf)
    return buf.getvalue()


def test_psd_import_real_file_rasterizes_pixel_layer() -> None:
    saved: list[tuple[str, int]] = []

    def save(data: bytes, name: str) -> str:
        saved.append((name, len(data)))
        return "a" * 24

    res = import_binary(_psd_bytes(), "design.psd", None, save)
    p = parse_preset(res.preset)
    assert p.layers[0].type == "image" and p.layers[0].src == "asset:" + "a" * 24  # type: ignore[union-attr]
    assert saved and p.name == "design"


def test_psd_text_layer_properties_and_reports(monkeypatch: pytest.MonkeyPatch) -> None:
    text = FakeLayer(
        kind="type",
        name="Title",
        visible=True,
        left=100,
        top=100,
        width=300,
        height=60,
        opacity=128,
        text="Hello\r",
        blend_mode=SimpleNamespace(name="MULTIPLY"),
        clipping_layer=True,
        engine_dict={
            "StyleRun": {
                "RunArray": [
                    {
                        "StyleSheet": {
                            "StyleSheetData": {
                                "FontSize": 40.0,
                                "FillColor": {"Values": [1, 1, 0, 0]},
                                "Font": 0,
                            }
                        }
                    }
                ]
            }
        },
        resource_dict={"FontSet": [{"Name": "'Inter-Bold'"}]},
    )
    hidden = FakeLayer(kind="pixel", name="Hid", visible=False, left=0, top=0, width=5, height=5, opacity=255)
    smart = FakeLayer(
        kind="smartobject",
        name="Photo",
        visible=True,
        left=0,
        top=0,
        width=50,
        height=50,
        opacity=255,
        blend_mode=SimpleNamespace(name="NORMAL"),
        clipping_layer=False,
    )
    fake_psd = SimpleNamespace(width=1080, height=1080, __iter__=None)
    monkeypatch.setattr(psdmod.PSDImage, "open", lambda f: fake_psd)
    monkeypatch.setattr(psdmod, "_walk", lambda psd: iter([text, hidden, smart]))
    res = psdmod.import_psd(b"8BPS", "x", lambda d, n: "b" * 24, {"Inter"})
    p = parse_preset(res.preset)
    t = p.layers[0]
    assert (
        t.type == "text" and t.value == "Hello" and t.color == "#ff0000" and t.opacity == pytest.approx(0.502, abs=1e-3)
    )
    un = " | ".join(res.report.unsupported_items)
    assert "blend mode MULTIPLY" in un and "clipping" in un and "hidden layer" in un
    assert "smartobject layer" in un and "layer effects" in un


def test_psd_errors_and_dispatch() -> None:
    with pytest.raises(UnsupportedMediaError):
        import_binary(b"nope", "a.psd", None, lambda d, n: "x")
    with pytest.raises(UnsupportedMediaError):
        import_binary(b"<html>", "a.svg", None, lambda d, n: "x")
    with pytest.raises(UnsupportedMediaError):
        import_binary(b"hello", "a.xmp", None, lambda d, n: "x")
    with pytest.raises(UnsupportedMediaError, match="unsupported import type"):
        import_binary(b"x", "a.exe", None, lambda d, n: "x")
    res = import_binary(CUBE.encode(), "warm.cube", None, lambda d, n: "c" * 24)
    assert parse_preset(res.preset).layers[0].lut == "c" * 24  # type: ignore[union-attr]

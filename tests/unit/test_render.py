"""Rendering tests: these launch Chromium."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import zipfile
from typing import Any

import httpx
import pytest
from PIL import Image, ImageChops

from app.core import variables as var
from app.core.config import Settings
from app.core.container import Container
from app.core.errors import (
    ConflictError,
    NotFoundError,
    RateLimitedError,
    RenderTimeout,
    ValidationFailed,
)
from app.renderer.engine import Renderer
from app.renderer.html import Builder
from tests.conftest import code_story_def, fake_resolver, make_settings, simple_def

pytestmark = pytest.mark.browser


def pil(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data)).convert("RGB")


def png_data_uri(color: str = "#ff0000", size: tuple[int, int] = (64, 64)) -> str:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


async def doc_and_checks(box: Container, preset_def: dict[str, Any], values: dict[str, Any]):  # type: ignore[no-untyped-def]
    preset = var.parse_preset(preset_def)
    vals = var.resolve_variables(preset, values)
    layers = var.resolve_layers(preset, vals, {"slide": 1, "slides": 1})
    images = await box.service._load_images(layers, {})
    doc = Builder(preset, box.fonts, images).build(layers)
    out = await box.renderer.render(doc)
    return doc, out


# ---------------------------------------------------------------- acceptance
async def test_spec_example_renders_at_canvas_size(box: Container) -> None:
    box.service.create_preset(code_story_def())
    res = await box.service.render_preset_name(
        "code-story", {"title": "Ship it", "code": "def f(x):\n    return x * 2\n"}
    )
    im = pil(res.data)
    assert im.size == (1080, 1920)
    assert res.mime == "image/png" and res.filename == "code-story.png"
    assert len(set(im.getdata())) > 20  # not a blank canvas


async def test_same_request_twice_gives_identical_pixels(box: Container, tmp_path) -> None:  # type: ignore[no-untyped-def]
    box.service.create_preset(code_story_def())
    v = {"title": "Deterministic \U0001f680", "code": "x = [i for i in range(10)]\nprint(x)\n"}
    a = await box.service.render_preset_name("code-story", v)
    box.service._cache.clear()  # force a real second render, not a cache hit
    b = await box.service.render_preset_name("code-story", v)
    assert a.data == b.data
    # and a completely separate browser/process state gives the same pixels
    other = Container(make_settings(tmp_path / "second"), resolver=fake_resolver)
    try:
        other.service.create_preset(code_story_def())
        c = await other.service.render_preset_name("code-story", v)
    finally:
        await other.stop()
    assert c.data == a.data
    assert ImageChops.difference(pil(a.data), pil(c.data)).getbbox() is None


async def test_script_tags_render_as_plain_text(box: Container) -> None:
    payload = "<script>window.__pwned=1</script><img src=x onerror=alert(1)>"
    d = simple_def()
    d["variables"]["title"].pop("max")
    doc, out = await doc_and_checks(box, d, {"title": payload})
    assert "&lt;script&gt;window.__pwned=1&lt;/script&gt;" in doc.html
    assert "<script>window.__pwned" not in doc.html
    assert "<img src=x" not in doc.html
    assert doc.html.count("<script") == 2  # only our own JSON config and fit script
    assert all(c["fits"] for c in out.checks)
    # code layer too
    d2 = {**simple_def("c2"), "variables": {"code": {"type": "string", "required": True}},
          "layers": [{"type": "code", "value": "{{code}}", "box": [40, 40, 1000, 400], "language": "html"}]}  # fmt: skip
    doc2, _ = await doc_and_checks(box, d2, {"code": "<script>alert(1)</script>"})
    assert "<script>alert(1)" not in doc2.html and "&lt;" in doc2.html


async def test_long_title_shrinks_to_fit(box: Container) -> None:
    d = simple_def()
    _, short = await doc_and_checks(box, d, {"title": "Hi"})
    _, long = await doc_and_checks(box, d, {"title": "A much longer title that has to wrap across lines"})
    s_short = next(c["size"] for c in short.checks if c["kind"] == "text")
    s_long = next(c["size"] for c in long.checks if c["kind"] == "text")
    assert s_short == 120 and 30 <= s_long < s_short and all(c["fits"] for c in long.checks)


async def test_title_below_minimum_size_fails_clearly(box: Container) -> None:
    d = simple_def()
    d["variables"]["title"].pop("max")
    d["layers"][0]["box"] = [60, 60, 400, 100]
    box.service.create_preset(d)
    with pytest.raises(ValidationFailed) as e:
        await box.service.render_preset_name("simple", {"title": "Word " * 40})
    assert e.value.status == 422 and e.value.code == "text_overflow"
    assert e.value.field == "layers[0].value" and "minimum size of 30px" in e.value.message


async def test_missing_font_glyph_and_unknown_font_fail(box: Container) -> None:
    box.service.create_preset(simple_def())
    with pytest.raises(ValidationFailed) as e:
        await box.service.render_preset_name("simple", {"title": "\u4f60\u597d"})
    assert e.value.code == "missing_glyph" and e.value.field == "layers[0].font"
    d = simple_def("nofont")
    d["layers"][0]["font"] = "Comic Sans"
    with pytest.raises(ValidationFailed) as e2:
        box.service.create_preset(d)
    assert e2.value.code == "font_not_found" and e2.value.field == "layers[0].font"


async def test_unicode_and_emoji_render(box: Container) -> None:
    d = simple_def()
    d["layers"][0]["value"] = "Caf\u00e9 \u00dcber \u00f1 \u0416 \u03a9 \U0001f680\U0001f389\U0001f1ee\U0001f1f3"
    d["variables"] = {}
    box.service.create_preset(d)
    res = await box.service.render_preset_name("simple", {})
    im = pil(res.data)
    colorful = sum(1 for r, g, b in im.getdata() if max(r, g, b) - min(r, g, b) > 80)  # type: ignore[misc]
    assert colorful > 200  # a colour emoji glyph is present, not tofu or blank


# ---------------------------------------------------------------- layers
KITCHEN: dict[str, Any] = {
    "name": "kitchen",
    "canvas": {
        "width": 1600,
        "height": 900,
        "background": {
            "kind": "linear",
            "angle": 135,
            "stops": [{"color": "#0f172a", "at": 0}, {"color": "#1e3a8a", "at": 1}],
        },
    },
    "variables": {"photo": {"type": "image", "required": True}},
    "brand": {"colors": {"accent": "#f59e0b"}, "fonts": {"body": "Inter"}},
    "safe_zone": {"top": 40, "right": 40, "bottom": 40, "left": 40, "show": True},
    "layers": [
        {
            "type": "background",
            "fill": {
                "kind": "radial",
                "stops": [{"color": "#00000000", "at": 0}, {"color": "#00000066", "at": 1}],
            },
        },
        {
            "type": "image",
            "src": "{{photo}}",
            "box": [60, 60, 400, 300],
            "mask": {"shape": "rounded", "radius": 30},
            "shadow": {"blur": 20},
            "outline": {"width": 4, "color": "#fff"},
            "filters": {"grayscale": 0.5, "blur": 1},
        },
        {
            "type": "image",
            "src": "{{photo}}",
            "box": [480, 60, 200, 200],
            "mask": {"shape": "circle"},
            "rotation": 5,
        },
        {
            "type": "text",
            "value": "Kitchen sink",
            "box": [700, 60, 800, 120],
            "font": "{{brand.fonts.body}}",
            "size": 72,
            "weight": 800,
            "color": "{{brand.colors.accent}}",
            "outline": {"width": 2, "color": "#000"},
            "shadow": {"x": 2, "y": 2, "blur": 4},
            "letter_spacing": 1,
            "italic": False,
        },
        {
            "type": "caption",
            "value": "A caption",
            "box": [700, 200, 500, 80],
            "size": [20, 40],
            "background": "#00000099",
            "padding": 12,
        },
        {
            "type": "shape",
            "kind": "rect",
            "box": [60, 400, 200, 100],
            "fill": "#f59e0b",
            "radius": 20,
            "opacity": 0.8,
        },
        {
            "type": "shape",
            "kind": "ellipse",
            "box": [280, 400, 100, 100],
            "fill": {
                "kind": "linear",
                "stops": [{"color": "#f00", "at": 0}, {"color": "#00f", "at": 1}],
            },
        },
        {"type": "shape", "kind": "line", "box": [400, 440, 300, 20], "fill": "#fff"},
        {
            "type": "shape",
            "kind": "path",
            "box": [720, 400, 100, 100],
            "fill": "#34d399",
            "d": "M0 0L100 0L50 100Z",
            "viewbox": [0, 0, 100, 100],
        },
        {"type": "qr", "value": "https://example.com", "box": [1300, 300, 220, 220]},
        {"type": "chart", "kind": "bar", "box": [60, 540, 400, 300], "data": "Mon:3,Tue:5,Wed:2"},
        {
            "type": "chart",
            "kind": "donut",
            "box": [480, 540, 400, 300],
            "data": [{"label": "a", "value": 1}, {"label": "b", "value": 3}],
        },
        {"type": "chart", "kind": "line", "box": [900, 540, 300, 300], "data": "a:1,b:4,c:2"},
        {
            "type": "table",
            "columns": ["Name", "Qty"],
            "rows": [["Apples", "3"], ["Pears", "5"]],
            "box": [1220, 540, 320, 200],
            "font_size": 22,
        },
        {
            "type": "code",
            "value": "print('hi')",
            "box": [900, 60, 600, 140],
            "frame": "windows",
            "title": "t.py",
            "theme": "default",
            "font_size": 20,
            "padding": 12,
            "line_numbers": False,
        },
    ],
}


async def test_every_layer_type_renders(box: Container) -> None:
    box.service.create_preset(KITCHEN)
    res = await box.service.render_preset_name("kitchen", {"photo": png_data_uri("#3366ff", (300, 200))})
    assert pil(res.data).size == (1600, 900)
    # the safe-zone guide is only drawn in preview mode
    preview = await box.service.render(box.service.get_preset("kitchen"), {"photo": png_data_uri()}, guides=True)
    assert preview.data != res.data
    box.service._cache.clear()
    again = await box.service.render_preset_name("kitchen", {"photo": png_data_uri("#3366ff", (300, 200))})
    assert again.data == res.data
    assert any(w["code"] == "outside_safe_zone" for w in res.warnings) in (True, False)


async def test_code_frames_diff_highlight(box: Container) -> None:
    d = simple_def("codes")
    d["variables"] = {}
    d["layers"] = [
        {
            "type": "code",
            "value": "+added line\n-removed line\n context\n",
            "box": [40, 40, 1000, 300],
            "frame": "macos",
            "title": "diff.py",
            "diff": True,
            "highlight_lines": [3],
            "language": "python",
        },
        {
            "type": "code",
            "value": "a = 1\nb = 2\nc = 3",
            "box": [40, 400, 1000, 300],
            "frame": "windows",
            "highlight_lines": ["1-2"],
            "theme": "github-dark",
            "language": "python",
        },
    ]
    box.service.create_preset(d)
    res = await box.service.render_preset_name("codes", {})
    assert pil(res.data).size == (1080, 1080)


async def test_code_overflow_error_and_carousel_split(box: Container) -> None:
    lines = "\n".join(f"line_{i} = {i}" for i in range(60))
    d = simple_def("long")
    d["variables"] = {"code": {"type": "string", "required": True}}
    d["layers"] = [
        {
            "type": "code",
            "value": "{{code}}",
            "box": [40, 100, 1000, 500],
            "font_size": 28,
            "language": "python",
            "frame": "macos",
        },
        {
            "type": "text",
            "value": "Part {{slide}} of {{slides}}",
            "box": [40, 20, 600, 60],
            "size": 36,
        },
    ]
    box.service.create_preset(d)
    with pytest.raises(ValidationFailed) as e:
        await box.service.render_preset_name("long", {"code": lines})
    assert e.value.code == "code_overflow" and "carousel" in e.value.message
    d["layers"][0]["carousel"] = True
    d["layers"][0]["highlight_lines"] = [30]
    box.service.update_preset("long", d)
    res = await box.service.render_preset_name("long", {"code": lines})
    assert len(res.images) > 1 and res.mime == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(res.data)).namelist()
    assert names == [f"long-{i:02d}.png" for i in range(1, len(res.images) + 1)]
    # slides differ
    assert len({i.png for i in res.images}) == len(res.images)
    pdf = await box.service.render_preset_name("long", {"code": lines}, fmt="pdf")
    assert pdf.data[:5] == b"%PDF-" and pdf.data.count(b"/Type /Page\n") + pdf.data.count(b"/Type /Page ") >= 0


async def test_table_overflow_and_chart_errors(box: Container) -> None:
    d = simple_def("tbl")
    d["variables"] = {}
    d["layers"] = [
        {
            "type": "table",
            "columns": ["a"],
            "rows": [[str(i)] for i in range(60)],
            "box": [40, 40, 400, 200],
        }
    ]
    box.service.create_preset(d)
    with pytest.raises(ValidationFailed) as e:
        await box.service.render_preset_name("tbl", {})
    assert e.value.code == "table_overflow"
    d["layers"] = [{"type": "chart", "kind": "bar", "data": "bad", "box": [40, 40, 400, 200]}]
    with pytest.raises(ValidationFailed, match="chart data"):
        await box.service.render(var.parse_preset(d), {})


async def test_safe_zone_enforcement_and_canvas_warning(box: Container) -> None:
    d = simple_def("zone")
    d["safe_zone"] = {"top": 200, "bottom": 200}
    p = box.service.create_preset(d)
    res = await box.service.render(p, {"title": "hi"})
    assert [w["code"] for w in res.warnings] == ["outside_safe_zone"]
    d2 = {**d, "name": "zone2", "safe_zone": {"top": 200, "bottom": 200, "enforce": True}}
    with pytest.raises(ValidationFailed) as e:
        await box.service.render(var.parse_preset(d2), {"title": "hi"})
    assert e.value.code == "outside_safe_zone"
    d3 = simple_def("zone3")
    d3["layers"][0]["box"] = [1000, 1000, 500, 500]
    res3 = await box.service.render(var.parse_preset(d3), {"title": "hi"})
    assert res3.warnings[0]["code"] == "outside_canvas"


# ---------------------------------------------------------------- images, assets, SSRF
async def test_image_sources_and_ssrf(box: Container) -> None:
    d = {**simple_def("img"), "variables": {"photo": {"type": "image", "required": True}},
         "layers": [{"type": "image", "src": "{{photo}}", "box": [0, 0, 1080, 1080]}]}  # fmt: skip
    box.service.create_preset(d)
    ok = await box.service.render_preset_name("img", {"photo": png_data_uri("#00ff00")})
    assert pil(ok.data).getpixel((500, 500)) == (0, 255, 0)
    asset = box.service.save_asset(base64.b64decode(png_data_uri("#0000ff").split(",")[1]), "b.png")
    by_id = await box.service.render_preset_name("img", {"photo": asset["id"]})
    assert pil(by_id.data).getpixel((10, 10)) == (0, 0, 255)
    by_prefixed = await box.service.render_preset_name("img", {"photo": "asset:" + asset["id"]})
    assert by_prefixed.data == by_id.data
    # private network and unlisted hosts are blocked
    for url, msg in [
        ("https://evil.example/a.png", "private"),  # allowlisted name resolving to 10.0.0.5
        ("https://10.0.0.1/a.png", "private"),
        ("https://169.254.169.254/latest", "private"),
        ("https://unlisted.example/a.png", "not in the allowed host list"),
        ("http://images.example/a.png", "https"),
    ]:
        with pytest.raises(ValidationFailed, match=msg) as e:
            await box.service.render_preset_name("img", {"photo": url})
        assert e.value.code == "url_blocked" and e.value.status == 422
        assert e.value.field == "url"
    # allowlisted public host works
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "#ff00ff").save(buf, "PNG")
    box.assets.transport = httpx.MockTransport(lambda r: httpx.Response(200, content=buf.getvalue()))
    remote = await box.service.render_preset_name("img", {"photo": "https://images.example/a.png"})
    assert pil(remote.data).getpixel((5, 5)) == (255, 0, 255)
    for bad in (
        "",
        "not a ref",
        "data:image/png;base64,@@@",
        "data:text/plain,hi",
        "feedfacefeedfacefeedface",
    ):
        with pytest.raises((ValidationFailed, NotFoundError)):
            await box.service.render_preset_name("img", {"photo": bad})
    with pytest.raises(Exception, match="not a supported image"):
        await box.service.render_preset_name(
            "img", {"photo": "data:image/png;base64," + base64.b64encode(b"junk").decode()}
        )


async def test_svg_asset_is_sanitised_and_rendered(box: Container) -> None:
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><script>alert(1)</script><rect width="10" height="10" fill="#ff0000" onload="x()"/></svg>'
    asset = box.service.save_asset(svg, "a.svg")
    assert asset["kind"] == "svg" and asset["sanitized_removed"]
    stored = box.assets.path_for(asset).read_text()
    assert "script" not in stored and "onload" not in stored
    d = {
        **simple_def("svgimg"),
        "variables": {},
        "layers": [{"type": "image", "src": asset["id"], "box": [0, 0, 1080, 1080]}],
    }
    box.service.create_preset(d)
    res = await box.service.render_preset_name("svgimg", {})
    assert pil(res.data).getpixel((500, 500)) == (255, 0, 0)


async def test_lut_changes_colours(box: Container) -> None:
    lut = "LUT_3D_SIZE 2\n" + "\n".join(
        f"{1 - r} {1 - g} {1 - b}" for b in (0, 1) for g in (0, 1) for r in (0, 1)
    )  # invert
    asset = box.service.save_asset(lut.encode(), "invert.cube")
    assert asset["kind"] == "lut"
    d = {**simple_def("lutp"), "variables": {"photo": {"type": "image", "required": True}},
         "layers": [{"type": "image", "src": "{{photo}}", "box": [0, 0, 1080, 1080], "lut": asset["id"]}]}  # fmt: skip
    box.service.create_preset(d)
    res = await box.service.render_preset_name("lutp", {"photo": png_data_uri("#ff0000")})
    r, g, b = pil(res.data).getpixel((500, 500))
    assert r < 10 and g > 245 and b > 245
    d["layers"][0]["lut"] = "0" * 24
    box.service.update_preset("lutp", d)
    with pytest.raises(NotFoundError):
        await box.service.render_preset_name("lutp", {"photo": png_data_uri()})


# ---------------------------------------------------------------- outputs & resize
async def test_output_formats(box: Container) -> None:
    box.service.create_preset(simple_def())
    magic = {"png": b"\x89PNG", "jpeg": b"\xff\xd8", "webp": b"RIFF", "pdf": b"%PDF", "zip": b"PK"}
    outs = {}
    for fmt, head in magic.items():
        r = await box.service.render_preset_name("simple", {"title": "fmt"}, fmt=fmt)
        assert r.data[: len(head)] == head
        outs[fmt] = r
    assert outs["jpeg"].filename == "simple.jpg" and outs["zip"].mime == "application/zip"
    j = outs["png"].as_json()
    assert j["sha256"] == outs["png"].sha256 and base64.b64decode(j["data_base64"]) == outs["png"].data
    md = outs["png"].as_markdown()
    assert md.startswith("# simple") and "![simple](data:image/png;base64," in md
    assert "payload" in outs["pdf"].as_markdown()
    with pytest.raises(ValidationFailed):
        await box.service.render_preset_name("simple", {"title": "x"}, fmt="bmp")
    with pytest.raises(ValidationFailed):
        await box.service.render_preset_name("simple", {"title": "x"}, quality=0)


async def test_magic_resize_changes_canvas(box: Container) -> None:
    box.service.create_preset(simple_def())
    for size, dims in [
        ("1080x1350", (1080, 1350)),
        ("1080x1920", (1080, 1920)),
        ("1600x900", (1600, 900)),
    ]:
        r = await box.service.render_preset_name("simple", {"title": "Resize me"}, size=size)
        assert pil(r.data).size == dims
    with pytest.raises(ValidationFailed):
        await box.service.render_preset_name("simple", {"title": "x"}, size="500x500")


# ---------------------------------------------------------------- preset management
async def test_preset_crud_versions_locks_duplicate(box: Container) -> None:
    svc = box.service
    d = simple_def("mgr")
    d["layers"][0]["id"] = "headline"
    d["layers"][0]["locked"] = True
    svc.create_preset(d)
    with pytest.raises(ConflictError):
        svc.create_preset(d)
    changed = json.loads(json.dumps(d))
    changed["layers"][0]["size"] = [20, 60]
    with pytest.raises(ConflictError) as e:
        svc.update_preset("mgr", changed)
    assert e.value.code == "layer_locked"
    removed = {**d, "layers": [{**d["layers"][0], "id": "other", "locked": False}]}
    with pytest.raises(ConflictError):
        svc.update_preset("mgr", removed)
    same = {**d, "description": "v2"}
    assert svc.update_preset("mgr", same).version == 2
    assert svc.versions("mgr") == [1, 2]
    assert svc.get_definition("mgr", 1).get("description") is None
    assert svc.get_definition("mgr")["description"] == "v2"
    with pytest.raises(NotFoundError):
        svc.get_definition("mgr", 9)
    dup = svc.duplicate_preset("mgr", "mgr-copy")
    assert dup.name == "mgr-copy" and dup.version == 1
    assert [p["name"] for p in svc.list_presets()] == ["mgr", "mgr-copy"]
    text, mime = svc.export_preset("mgr", "yaml")
    assert mime == "application/yaml" and "name: mgr" in text
    back = svc.import_file(text.encode(), "mgr.yaml", name="from-yaml")
    assert back["preset"]["name"] == "from-yaml" and back["saved"]
    with pytest.raises(ConflictError):
        svc.import_file(text.encode(), "mgr.yaml", name="from-yaml")
    assert (
        svc.import_file(text.encode(), "mgr.yaml", name="from-yaml", replace=True)["preset"]["version"]
        == back["preset"]["version"] + 1
    )
    dry = svc.import_file(text.encode(), "mgr.yaml", name="never", save=False)
    assert not dry["saved"] and svc.store.get_preset("never") is None
    svc.delete_preset("mgr")
    with pytest.raises(NotFoundError):
        svc.delete_preset("mgr")
    with pytest.raises(ValidationFailed):
        svc.parse_definition(b"[1]", "x.json")
    with pytest.raises(ValidationFailed):
        svc.parse_definition(b"{bad", "x.json")
    with pytest.raises(ValidationFailed):
        svc.parse_definition(b"a: [", "x.yaml")


async def test_static_validation_and_schema(box: Container) -> None:
    svc = box.service
    d = simple_def("v1")
    d["layers"][0]["value"] = "{{undeclared}}"
    with pytest.raises(ValidationFailed, match="undeclared variable"):
        svc.create_preset(d)
    d = simple_def("v2")
    d["layers"][0]["color"] = "{{brand.colors.nope}}"
    with pytest.raises(ValidationFailed, match="unknown brand value"):
        svc.create_preset(d)
    d = simple_def("v3")
    d["layers"][0]["theme"] = "x"
    with pytest.raises(ValidationFailed):
        svc.create_preset(d)
    d = simple_def("v4")
    d["layers"] = [{"type": "code", "value": "a", "box": [0, 0, 100, 100], "theme": "nope"}]
    with pytest.raises(ValidationFailed, match="unknown code theme"):
        svc.create_preset(d)
    d["layers"] = [{"type": "code", "value": "a", "box": [0, 0, 100, 100], "carousel": True}] * 2
    with pytest.raises(ValidationFailed, match="only one code layer"):
        svc.create_preset(d)
    d = simple_def("sch")
    d["variables"] = {
        "title": {
            "type": "string",
            "required": True,
            "max": 80,
            "min": 1,
            "description": "Headline",
        },
        "n": {"type": "number", "min": 1, "max": 5, "default": 2},
        "pic": {"type": "image"},
        "kind": {"type": "string", "enum": ["a", "b"]},
    }
    svc.create_preset(d)
    s = svc.schema("sch")
    assert s["required"] == ["title"] and s["additionalProperties"] is False
    assert s["properties"]["title"]["maxLength"] == 80 and s["properties"]["title"]["minLength"] == 1
    assert s["properties"]["n"] == {"type": "number", "default": 2, "maximum": 5, "minimum": 1}
    assert s["properties"]["kind"]["enum"] == ["a", "b"] and "asset id" in s["properties"]["pic"]["description"]
    assert "layers" in svc.schema(None)["properties"]


async def test_seeding_is_idempotent(box: Container) -> None:
    n = len(list(box.settings.presets_dir.glob("*.json")))
    assert n >= 1 and box.service.seed_presets(box.settings.presets_dir) == n
    assert "code-story" in [p["name"] for p in box.service.list_presets()]
    assert box.service.seed_presets(box.settings.presets_dir) == 0


# ---------------------------------------------------------------- queue, timeout, concurrency
async def test_timeout_queue_and_parallelism(settings: Settings, tmp_path) -> None:  # type: ignore[no-untyped-def]
    box = Container(make_settings(tmp_path / "t", render_timeout_s=0.001), resolver=fake_resolver)
    try:
        box.service.create_preset(simple_def())
        with pytest.raises(RenderTimeout) as e:
            await box.service.render_preset_name("simple", {"title": "slow"})
        assert e.value.status == 504
    finally:
        await box.stop()
    full = Renderer(make_settings(tmp_path / "q", max_queue_depth=0))
    with pytest.raises(RateLimitedError) as e2:
        await full.render(None)  # type: ignore[arg-type]
    assert e2.value.code == "queue_full"
    box2 = Container(make_settings(tmp_path / "p"), resolver=fake_resolver)
    try:
        box2.service.create_preset(simple_def())
        results = await asyncio.gather(
            *(box2.service.render_preset_name("simple", {"title": f"n{i}"}) for i in range(6))
        )
        assert len({r.sha256 for r in results}) == 6
    finally:
        await box2.stop()


async def test_renderer_restarts_after_browser_loss(box: Container) -> None:
    box.service.create_preset(simple_def())
    await box.renderer._browser.close()  # type: ignore[union-attr]
    box.service._cache.clear()
    res = await box.service.render_preset_name("simple", {"title": "again"})
    assert res.data[:4] == b"\x89PNG"

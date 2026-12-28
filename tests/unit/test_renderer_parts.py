from __future__ import annotations

import pytest

from app.core.config import ROOT
from app.core.errors import ValidationFailed
from app.core.models import (
    CodeLayer,
    DataPoint,
    Filters,
    Gradient,
    GradientStop,
    Mask,
    Outline,
    Shadow,
)
from app.renderer import code as codemod
from app.renderer import css, encode, graphics
from app.renderer.fonts import FontRegistry, is_emoji_like


# ---------------------------------------------------------------- css
@pytest.mark.parametrize("ok", ["#fff", "#ffffff", "#ffffff80", "rgb(1,2,3)", "rgba(0,0,0,.5)", "tomato"])
def test_valid_colors(ok: str) -> None:
    assert css.color(ok) == ok


@pytest.mark.parametrize("bad", ["red;background:url(http://x)", "url(x)", "#12", "expression(1)", "red}</style>", ""])
def test_css_injection_is_rejected(bad: str) -> None:
    with pytest.raises(ValidationFailed) as e:
        css.color(bad, "layers[0].color")
    assert e.value.field == "layers[0].color"


def test_fill_filters_shadow_mask() -> None:
    g = Gradient(
        kind="linear",
        angle=90,
        stops=[GradientStop(color="#000", at=0), GradientStop(color="#fff", at=1)],
    )
    assert css.fill(g) == "linear-gradient(90deg, #000 0%, #fff 100%)"
    r = Gradient(kind="radial", stops=g.stops)
    assert css.fill(r).startswith("radial-gradient")
    assert css.solid_color(g) == "#000"
    assert css.filters(None) == ""
    f = css.filters(
        Filters(
            blur=2,
            brightness=1.2,
            contrast=1.1,
            saturate=0.5,
            grayscale=1,
            sepia=0.2,
            invert=1,
            hue_rotate=10,
        )
    )
    assert "blur(2px)" in f and "hue-rotate(10deg)" in f
    assert css.box_shadow(Shadow(), Outline(width=3, color="#f00"), None).startswith("0 0 0 3px #f00")
    assert css.text_shadow(None, None) == ""
    assert "border-radius:24px" in css.mask_css(Mask())
    assert "50%" in css.mask_css(Mask(shape="circle"))
    assert "mask-image" in css.mask_css(Mask(shape="fade_bottom"))
    assert css.mask_css(None) == ""
    assert css.num(1.50000) == "1.5" and css.num(0) == "0"


# ---------------------------------------------------------------- graphics
def test_qr_svg_and_limits() -> None:
    svg = str(graphics.qr_svg("https://example.com", "#000", "#fff", 2, "M", "f"))
    assert svg.startswith("<svg") and "<path" in svg
    assert str(graphics.qr_svg("https://example.com", "#000", "#fff", 2, "M", "f")) == svg
    with pytest.raises(ValidationFailed):
        graphics.qr_svg("", "#000", "#fff", 2, "M", "f")
    with pytest.raises(ValidationFailed, match="too long"):
        graphics.qr_svg("x" * 5000, "#000", "#fff", 2, "H", "f")


def test_path_and_line_svg() -> None:
    assert "M0 0L10 10Z" in str(graphics.path_svg("M0 0L10 10Z", "#000", 10, 10, None, "f"))
    with pytest.raises(ValidationFailed):
        graphics.path_svg("M0 0<script>", "#000", 10, 10, None, "f")
    assert "<line" in str(graphics.line_svg("#000", 4, 100, 10, "f"))


def test_parse_points_and_table() -> None:
    assert [p.value for p in graphics.parse_points("a:1, b:2.5", "f")] == [1, 2.5]
    assert graphics.parse_points('[{"label":"x","value":3}, 4]', "f")[1].label == "2"
    for bad in ("", "a:zzz", "[1,"):
        with pytest.raises(ValidationFailed):
            graphics.parse_points(bad, "f")
    with pytest.raises(ValidationFailed, match="at most"):
        graphics.parse_points([DataPoint(label=str(i), value=1) for i in range(30)], "f")
    cols, rows = graphics.parse_table("a,b", "1,2\n3,4", "f")
    assert cols == ["a", "b"] and rows == [["1", "2"], ["3", "4"]]
    cols, rows = graphics.parse_table(["a"], '[["x"],["y"]]', "f")
    assert rows == [["x"], ["y"]]
    with pytest.raises(ValidationFailed, match="expected 2"):
        graphics.parse_table(["a", "b"], [["1"]], "f")


@pytest.mark.parametrize("kind", ["bar", "line", "pie", "donut"])
def test_chart_svg_escapes_labels(kind: str) -> None:
    pts = [
        DataPoint(label="<b>x</b>", value=3),
        DataPoint(label="y", value=-1),
        DataPoint(label="z", value=5),
    ]
    svg = str(graphics.chart_svg(kind, pts, ["#f00", "#0f0"], "Inter", 20, "#fff", True, 600, 400, "f"))
    assert "<b>" not in svg and "&lt;b&gt;" in svg
    assert svg.count("<svg") == 1


def test_chart_edge_cases() -> None:
    with pytest.raises(ValidationFailed, match="zero"):
        graphics.chart_svg(
            "pie",
            [DataPoint(label="a", value=0)],
            ["#f00"],
            "Inter",
            20,
            "#fff",
            True,
            100,
            100,
            "f",
        )
    one = graphics.chart_svg(
        "donut",
        [DataPoint(label="a", value=1)],
        ["#f00"],
        "Inter",
        20,
        "#fff",
        False,
        300,
        200,
        "f",
    )
    assert "<circle" in str(one)


# ---------------------------------------------------------------- code
def _layer(**kw) -> CodeLayer:  # type: ignore[no-untyped-def]
    base = {"box": (0, 0, 500, 500), "value": "a = 1\nb = '<x>'\n", "language": "python"}
    base.update(kw)
    return CodeLayer(**base)


def test_code_lines_escape_and_highlight() -> None:
    lines = codemod.build_lines(_layer(highlight_lines=[2]), "f")
    assert len(lines) == 2
    assert lines[1].highlighted and not lines[0].highlighted
    assert "&lt;x&gt;" in str(lines[1].html) and "<x>" not in str(lines[1].html)


def test_code_diff_markers() -> None:
    lines = codemod.build_lines(_layer(diff=True, value="+new\n-old\n same\n"), "f")
    assert [ln.marker for ln in lines] == ["+", "-", ""]
    assert "same" in str(lines[2].html) and "new" in str(lines[0].html)


def test_code_errors() -> None:
    with pytest.raises(ValidationFailed, match="unknown language"):
        codemod.build_lines(_layer(language="nope-lang"), "f")
    with pytest.raises(ValidationFailed, match="unknown code theme"):
        codemod.theme_info("nope-theme")
    with pytest.raises(ValidationFailed, match="outside the code"):
        codemod.build_lines(_layer(highlight_lines=[9]), "f")
    with pytest.raises(ValidationFailed, match="invalid highlight"):
        codemod.parse_highlight(["x"], 5, "f")
    assert codemod.parse_highlight([1, "3-4"], 5, "f") == {1, 3, 4}
    with pytest.raises(ValidationFailed, match="too long"):
        codemod.build_lines(_layer(value="x" * 300_000), "f")


def test_theme_info_and_capacity() -> None:
    assert codemod.theme_info("monokai").dark
    assert not codemod.theme_info("default").dark
    assert "monokai" in codemod.available_themes()
    assert codemod.capacity(1100, 56, 28, 28, 1.5) == (1100 - 56 - 56) // 42
    assert codemod.line_px(28, 1.5) == 42


# ---------------------------------------------------------------- fonts & encode
def test_registry_bundled_fonts_and_glyph_checks(tmp_path) -> None:  # type: ignore[no-untyped-def]
    reg = FontRegistry(ROOT / "fonts", tmp_path, None)
    assert {"Inter", "JetBrains Mono"} <= set(reg.families())
    assert reg.missing_glyphs("Inter", "Hello, world! \u00e9\u00fc \U0001f680") == []
    assert reg.missing_glyphs("Inter", "\u4f60\u597d") == ["\u4f60", "\u597d"]
    with pytest.raises(ValidationFailed) as e:
        reg.faces_for("Comic Sans", "layers[0].font")
    assert e.value.code == "font_not_found" and e.value.field == "layers[0].font"
    assert is_emoji_like("\U0001f680") and not is_emoji_like("a")


def test_encoders_are_deterministic() -> None:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (64, 32), "#336699").save(buf, "PNG")
    png = buf.getvalue()
    assert encode.encode_one(png, "jpeg")[:2] == b"\xff\xd8"
    assert encode.encode_one(png, "webp")[:4] == b"RIFF"
    pdf = encode.encode_one(png, "pdf")
    assert pdf[:5] == b"%PDF-" and pdf == encode.encode_pdf([png])
    z1, z2 = encode.make_zip([("a.png", png)]), encode.make_zip([("a.png", png)])
    assert z1 == z2
    assert encode.normalize_format("JPG") == "jpeg"
    with pytest.raises(ValidationFailed):
        encode.normalize_format("gif")
    with pytest.raises(ValidationFailed):
        encode.encode_one(png, "zip")

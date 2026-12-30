"""The bundled example presets must stay valid, clean and deterministic."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.core import variables as var
from app.core.config import ROOT
from app.core.container import Container
from app.core.errors import ValidationFailed
from app.renderer.html import Builder
from tests.conftest import simple_def

pytestmark = pytest.mark.browser

PRESET_FILES = sorted((ROOT / "presets").glob("*.json"))
EXPECTED = {
    "aurora-quote",
    "bento-dashboard",
    "code-carousel",
    "code-story",
    "editorial-cover",
    "event-ticket",
    "glitch-terminal",
    "launch-mesh",
    "neo-brutalist-announcement",
    "podcast-cover",
    "synthwave-story",
    "testimonial-soft",
}


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def test_the_expected_examples_are_present() -> None:
    assert {load(p)["name"] for p in PRESET_FILES} == EXPECTED
    assert all(load(p)["name"] == p.stem for p in PRESET_FILES)


@pytest.mark.parametrize("path", PRESET_FILES, ids=lambda p: p.stem)
async def test_example_renders_from_defaults_without_warnings(box: Container, path: Path) -> None:
    preset = box.service.create_preset(load(path))
    for name, spec in preset.variables.items():
        assert spec.default is not None, f"variable {name} has no default, the UI would open with an error"
    res = await box.service.render(preset, {})
    assert res.mime == "image/png", "examples must give a single image so the UI can preview them"
    assert res.warnings == []
    assert res.images[0].width == preset.canvas.width
    assert len(set(res.data[::97])) > 10  # not a blank canvas
    box.service._cache.clear()
    again = await box.service.render(preset, {})
    assert again.data == res.data  # deterministic


async def test_seeding_installs_every_example_once(box: Container) -> None:
    assert box.service.seed_presets(box.settings.presets_dir) == len(EXPECTED)
    assert {p["name"] for p in box.service.list_presets()} == EXPECTED
    assert box.service.seed_presets(box.settings.presets_dir) == 0


async def test_examples_react_to_variables(box: Container) -> None:
    box.service.seed_presets(box.settings.presets_dir)
    base = await box.service.render_preset_name("aurora-quote", {})
    changed = await box.service.render_preset_name("aurora-quote", {"quote": "Short and sweet.", "author": "Someone"})
    assert base.data != changed.data
    slides = await box.service.render_preset_name(
        "code-carousel", {"code": "\n".join(f"x{i} = {i}" for i in range(40))}
    )
    assert len(slides.images) >= 3 and slides.mime == "application/zip"
    with pytest.raises(ValidationFailed) as e:
        await box.service.render_preset_name("neo-brutalist-announcement", {"headline": "x" * 80})
    assert e.value.field == "variables.headline"  # max length is enforced
    resized = await box.service.render_preset_name("testimonial-soft", {}, size="1080x1350")
    assert (resized.images[0].width, resized.images[0].height) == (1080, 1350)


# ---------------------------------------------------------------- engine features added with the examples
def doc_html(box: Container, definition: dict[str, Any]) -> str:
    preset = var.parse_preset(definition)
    layers = var.resolve_layers(preset, var.resolve_variables(preset, {}))
    return Builder(preset, box.fonts, {}).build(layers).html


async def test_text_transform_is_applied_and_glyph_checked_on_the_uppercase(box: Container) -> None:
    d = simple_def("tr")
    d["variables"] = {}
    d["layers"][0].update(value="quiet words", transform="uppercase")
    html = doc_html(box, d)
    assert "text-transform:uppercase" in html and "quiet words" in html
    d["layers"][0].update(transform="sideways")
    with pytest.raises(ValidationFailed):
        var.parse_preset(d)
    res = await box.service.render(
        var.parse_preset(
            {
                **simple_def("tr2"),
                "variables": {},
                "layers": [{**simple_def()["layers"][0], "value": "caf\u00e9 lower", "transform": "uppercase"}],
            }
        ),
        {},
    )
    assert res.data[:4] == b"\x89PNG"


def test_blur_limit_and_bleed_flag() -> None:
    d = simple_def("bl")
    d["layers"].append(
        {"type": "shape", "kind": "ellipse", "box": [0, 0, 100, 100], "filters": {"blur": 300}, "bleed": True}
    )
    assert var.parse_preset(d).layers[1].bleed is True  # type: ignore[union-attr]
    d["layers"][1]["filters"]["blur"] = 301
    with pytest.raises(ValidationFailed, match="less than or equal to 300"):
        var.parse_preset(d)


async def test_bleed_layers_do_not_warn_but_others_do(box: Container) -> None:
    d = simple_def("bleed")
    d["variables"] = {}
    d["safe_zone"] = {"top": 100, "bottom": 100, "left": 100, "right": 100}
    d["layers"] = [
        {"type": "shape", "kind": "rect", "box": [-50, -50, 400, 400], "fill": "#f00"},
        {"type": "shape", "kind": "rect", "box": [-50, 500, 400, 400], "fill": "#0f0", "bleed": True},
    ]
    res = await box.service.render(var.parse_preset(d), {})
    assert [w["field"] for w in res.warnings] == [
        "layers[0].box",
        "layers[0].box",
    ]  # canvas + safe zone, first layer only


def test_empty_highlight_entries_are_ignored() -> None:
    from app.renderer.code import parse_highlight

    assert parse_highlight(["", "  ", 2, "3-4"], 5, "f") == {2, 3, 4}


async def test_round_shapes_get_round_shadows(box: Container) -> None:
    d = simple_def("round")
    d["variables"] = {}
    d["layers"] = [
        {
            "type": "shape",
            "kind": "ellipse",
            "box": [100, 100, 300, 300],
            "fill": "#fff",
            "shadow": {"blur": 40, "spread": 10},
        }
    ]
    html = doc_html(box, d)
    assert "box-shadow:" in html and "border-radius:50%;" in html.split("box-shadow:")[1].split('"')[0]

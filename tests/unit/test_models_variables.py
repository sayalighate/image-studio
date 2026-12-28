from __future__ import annotations

import pytest

from app.core.errors import ValidationFailed
from app.core.models import preset_json_schema
from app.core.variables import (
    parse_preset,
    resolve_layers,
    resolve_variables,
    substitute_str,
    used_variables,
)
from tests.conftest import code_story_def, simple_def


def test_spec_example_is_valid() -> None:
    p = parse_preset(code_story_def())
    assert p.canvas.width == 1080
    assert p.layers[0].type == "text"
    assert p.layers[0].size == (40, 88)


def test_json_schema_lists_layer_types() -> None:
    text = str(preset_json_schema())
    for t in ("background", "image", "text", "code", "caption", "shape", "qr", "chart", "table"):
        assert f"'{t}'" in text


@pytest.mark.parametrize(
    "mutate,fragment",
    [
        (lambda d: d["canvas"].update(width=1000), "canvas must be one of"),
        (lambda d: d.update(name="Bad Name"), "name must match"),
        (lambda d: d["layers"][0].update(size=[90, 40]), "min <= max"),
        (lambda d: d["layers"][0].update(locked=True), "locked layers need an id"),
        (lambda d: d["layers"][0].update(bogus=1), "Extra inputs"),
        (lambda d: d["layers"][0].update(box=[0, 0, 0, 10]), "positive"),
        (lambda d: d.update(layers=[]), "at least 1"),
    ],
)
def test_invalid_presets_name_the_problem(mutate, fragment) -> None:  # type: ignore[no-untyped-def]
    d = simple_def()
    mutate(d)
    with pytest.raises(ValidationFailed) as e:
        parse_preset(d)
    assert fragment in e.value.message
    assert e.value.field


def test_duplicate_layer_ids_rejected() -> None:
    d = simple_def()
    d["layers"] = [{**d["layers"][0], "id": "a"}, {**d["layers"][0], "id": "a"}]
    with pytest.raises(ValidationFailed, match="duplicate layer id"):
        parse_preset(d)


def test_missing_required_variable_names_field() -> None:
    p = parse_preset(simple_def())
    with pytest.raises(ValidationFailed) as e:
        resolve_variables(p, {})
    assert e.value.field == "variables.title"
    assert e.value.status == 422


def test_variable_checks() -> None:
    d = simple_def()
    d["variables"] = {
        "title": {"type": "string", "required": True, "max": 5},
        "n": {"type": "number", "min": 1, "max": 10, "default": 3},
        "flag": {"type": "bool"},
        "pick": {"type": "string", "enum": ["a", "b"]},
    }
    p = parse_preset(d)
    with pytest.raises(ValidationFailed, match="at most 5"):
        resolve_variables(p, {"title": "toolong"})
    with pytest.raises(ValidationFailed, match="unknown variable"):
        resolve_variables(p, {"title": "ok", "zzz": 1})
    with pytest.raises(ValidationFailed, match=">= 1"):
        resolve_variables(p, {"title": "ok", "n": 0})
    with pytest.raises(ValidationFailed, match="must be a number"):
        resolve_variables(p, {"title": "ok", "n": "abc"})
    with pytest.raises(ValidationFailed, match="one of"):
        resolve_variables(p, {"title": "ok", "pick": "c"})
    with pytest.raises(ValidationFailed, match="true or false"):
        resolve_variables(p, {"title": "ok", "flag": "maybe"})
    out = resolve_variables(p, {"title": "ok", "n": "7", "flag": "yes"})
    assert out == {"title": "ok", "n": 7, "flag": True}
    assert resolve_variables(p, {"title": "ok"})["n"] == 3


def test_substitution_and_brand_and_unknown() -> None:
    d = simple_def()
    d["brand"] = {"colors": {"primary": "#ff0000"}}
    d["layers"][0]["color"] = "{{brand.colors.primary}}"
    d["layers"][0]["value"] = "Hi {{ title }}!"
    p = parse_preset(d)
    layers = resolve_layers(p, {"title": "Bob"})
    assert layers[0].value == "Hi Bob!"
    assert layers[0].color == "#ff0000"
    assert used_variables(p) == {"title", "brand.colors.primary"}
    with pytest.raises(ValidationFailed, match="unknown variable 'nope'"):
        substitute_str("{{nope}}", {}, "layers[0].value", set())
    assert substitute_str("[{{opt}}]", {}, "f", {"opt"}) == "[]"
    assert substitute_str("{{b}}", {"b": True}, "f", set()) == "true"


def test_substituted_markup_stays_text() -> None:
    p = parse_preset(simple_def())
    layers = resolve_layers(p, {"title": "<script>alert(1)</script>"})
    assert layers[0].value == "<script>alert(1)</script>"

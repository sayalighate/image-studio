"""Variable validation and {{template}} substitution.

Substituted values are plain strings. They are escaped later, at HTML build time,
so a value such as "<script>" can never become markup.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import ValidationError

from app.core.errors import ValidationFailed
from app.core.models import LAYER_ADAPTER, Preset, VarSpec

TEMPLATE_RE = re.compile(r"\{\{\s*([A-Za-z_][\w.\-]*)\s*\}\}")
_TRUE = {"true", "1", "yes", "on"}
_FALSE = {"false", "0", "no", "off"}


def pydantic_to_studio(err: ValidationError, prefix: str = "") -> ValidationFailed:
    first = err.errors()[0]
    loc = ".".join(str(p) for p in first["loc"])
    field = f"{prefix}.{loc}".strip(".") if prefix else loc
    msg = str(first["msg"]).removeprefix("Value error, ")
    return ValidationFailed(msg, field=field or prefix or "preset")


def parse_preset(data: dict[str, Any]) -> Preset:
    try:
        return Preset.model_validate(data)
    except ValidationError as e:
        raise pydantic_to_studio(e) from e


def _coerce(name: str, spec: VarSpec, value: Any) -> Any:
    field = f"variables.{name}"
    t = spec.type
    if t == "number":
        if isinstance(value, bool):
            raise ValidationFailed("must be a number", field)
        if isinstance(value, str):
            try:
                value = float(value)
            except ValueError as e:
                raise ValidationFailed("must be a number", field) from e
        if not isinstance(value, int | float):
            raise ValidationFailed("must be a number", field)
        if spec.max is not None and value > spec.max:
            raise ValidationFailed(f"must be <= {spec.max:g}", field)
        if spec.min is not None and value < spec.min:
            raise ValidationFailed(f"must be >= {spec.min:g}", field)
        out: Any = int(value) if float(value).is_integer() else value
    elif t == "bool":
        if isinstance(value, str) and value.lower() in _TRUE | _FALSE:
            value = value.lower() in _TRUE
        if not isinstance(value, bool):
            raise ValidationFailed("must be true or false", field)
        out = value
    else:  # string, image, color
        if not isinstance(value, str):
            if isinstance(value, int | float) and not isinstance(value, bool) and t == "string":
                value = str(value)
            else:
                raise ValidationFailed("must be a string", field)
        if spec.max is not None and len(value) > spec.max:
            raise ValidationFailed(f"must be at most {int(spec.max)} characters", field)
        if spec.min is not None and len(value) < spec.min:
            raise ValidationFailed(f"must be at least {int(spec.min)} characters", field)
        out = value
    if spec.enum is not None and out not in spec.enum:
        raise ValidationFailed(f"must be one of {spec.enum}", field)
    return out


def resolve_variables(preset: Preset, supplied: dict[str, Any] | None) -> dict[str, Any]:
    supplied = dict(supplied or {})
    for key in supplied:
        if key not in preset.variables:
            raise ValidationFailed(f"unknown variable '{key}'", f"variables.{key}")
    out: dict[str, Any] = {}
    for name, spec in preset.variables.items():
        if name in supplied and supplied[name] is not None:
            out[name] = _coerce(name, spec, supplied[name])
        elif spec.default is not None:
            out[name] = _coerce(name, spec, spec.default)
        elif spec.required:
            raise ValidationFailed(f"missing required variable '{name}'", f"variables.{name}")
    return out


def build_context(preset: Preset, values: dict[str, Any]) -> dict[str, Any]:
    ctx: dict[str, Any] = dict(values)
    if preset.brand:
        for k, v in preset.brand.colors.items():
            ctx[f"brand.colors.{k}"] = v
        for k, v in preset.brand.fonts.items():
            ctx[f"brand.fonts.{k}"] = v
        if preset.brand.logo:
            ctx["brand.logo"] = preset.brand.logo
    return ctx


def substitute_str(text: str, ctx: dict[str, Any], field: str, declared: set[str]) -> str:
    def repl(m: re.Match[str]) -> str:
        name = m.group(1)
        if name in ctx:
            v = ctx[name]
            if isinstance(v, bool):
                return "true" if v else "false"
            return str(v)
        if name in declared:  # declared but optional and not supplied
            return ""
        raise ValidationFailed(f"unknown variable '{name}'", field)

    return TEMPLATE_RE.sub(repl, text)


def _walk(obj: Any, ctx: dict[str, Any], field: str, declared: set[str]) -> Any:
    if isinstance(obj, str):
        return substitute_str(obj, ctx, field, declared)
    if isinstance(obj, list | tuple):
        return [_walk(v, ctx, f"{field}[{i}]", declared) for i, v in enumerate(obj)]
    if isinstance(obj, dict):
        return {k: _walk(v, ctx, f"{field}.{k}", declared) for k, v in obj.items()}
    return obj


def resolve_layers(preset: Preset, values: dict[str, Any], extra: dict[str, Any] | None = None) -> list[Any]:
    """Return fully substituted, re-validated layer models."""
    ctx = build_context(preset, values)
    ctx.update(extra or {})
    declared = set(preset.variables)
    out = []
    for i, layer in enumerate(preset.layers):
        field = f"layers[{i}]"
        raw = _walk(layer.model_dump(mode="python", exclude_none=True), ctx, field, declared)
        try:
            out.append(LAYER_ADAPTER.validate_python(raw))
        except ValidationError as e:
            raise pydantic_to_studio(e, field) from e
    return out


def used_variables(preset: Preset) -> set[str]:
    found: set[str] = set()

    def walk(o: Any) -> None:
        if isinstance(o, str):
            found.update(TEMPLATE_RE.findall(o))
        elif isinstance(o, list | tuple):
            for v in o:
                walk(v)
        elif isinstance(o, dict):
            for v in o.values():
                walk(v)

    walk([layer.model_dump(mode="python") for layer in preset.layers])
    return found

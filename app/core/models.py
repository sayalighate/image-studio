"""Preset schema (Pydantic v2). The single source of truth for REST, MCP and CLI."""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator, model_validator

ALLOWED_SIZES: frozenset[tuple[int, int]] = frozenset({(1080, 1080), (1080, 1350), (1080, 1920), (1600, 900)})
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")

Box = tuple[int, int, int, int]  # x, y, width, height


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- design
class GradientStop(Strict):
    color: str
    at: float = Field(ge=0, le=1)


class Gradient(Strict):
    kind: Literal["linear", "radial"] = "linear"
    angle: float = 180.0
    stops: list[GradientStop] = Field(min_length=2, max_length=12)


Fill = str | Gradient


class Shadow(Strict):
    x: float = 0
    y: float = 8
    blur: float = Field(24, ge=0, le=200)
    spread: float = 0
    color: str = "rgba(0,0,0,0.35)"


class Outline(Strict):
    width: float = Field(2, ge=0, le=100)
    color: str = "#000000"


class Filters(Strict):
    blur: float = Field(0, ge=0, le=300)
    brightness: float = Field(1, ge=0, le=5)
    contrast: float = Field(1, ge=0, le=5)
    saturate: float = Field(1, ge=0, le=5)
    grayscale: float = Field(0, ge=0, le=1)
    sepia: float = Field(0, ge=0, le=1)
    invert: float = Field(0, ge=0, le=1)
    hue_rotate: float = Field(0, ge=-360, le=360)


class Mask(Strict):
    shape: Literal["rounded", "circle", "ellipse", "fade_bottom", "fade_top"] = "rounded"
    radius: float = Field(24, ge=0, le=2000)


# --------------------------------------------------------------------------- layers
class LayerBase(Strict):
    id: str | None = Field(None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    box: Box
    opacity: float = Field(1.0, ge=0, le=1)
    rotation: float = Field(0.0, ge=-360, le=360)
    visible: bool = True
    locked: bool = False
    bleed: bool = False  # decorative: may extend past the canvas or safe zone without a warning
    shadow: Shadow | None = None
    outline: Outline | None = None
    filters: Filters | None = None
    mask: Mask | None = None

    @field_validator("box")
    @classmethod
    def _box_positive(cls, v: Box) -> Box:
        if v[2] <= 0 or v[3] <= 0:
            raise ValueError("box width and height must be positive")
        return v


class BackgroundLayer(LayerBase):
    type: Literal["background"] = "background"
    box: Box = (0, 0, 1, 1)  # ignored: always covers the canvas
    fill: Fill | None = None
    src: str | None = None
    fit: Literal["cover", "contain", "fill"] = "cover"


class TextLayer(LayerBase):
    type: Literal["text"] = "text"
    value: str
    font: str = "Inter"
    size: int | tuple[int, int] = 48
    weight: int = Field(400, ge=100, le=900)
    italic: bool = False
    transform: Literal["none", "uppercase", "lowercase", "capitalize"] = "none"
    color: str = "#ffffff"
    align: Literal["left", "center", "right", "justify"] = "left"
    valign: Literal["top", "middle", "bottom"] = "top"
    line_height: float = Field(1.2, ge=0.8, le=3)
    letter_spacing: float = Field(0, ge=-20, le=100)

    @field_validator("size")
    @classmethod
    def _size_ok(cls, v: int | tuple[int, int]) -> int | tuple[int, int]:
        lo, hi = (v, v) if isinstance(v, int) else v
        if lo < 6 or hi > 600 or lo > hi:
            raise ValueError("size must satisfy 6 <= min <= max <= 600")
        return v


class CaptionLayer(TextLayer):
    type: Literal["caption"] = "caption"  # type: ignore[assignment]
    background: Fill = "rgba(0,0,0,0.6)"
    padding: int = Field(16, ge=0, le=200)
    radius: float = Field(12, ge=0, le=500)


class ImageLayer(LayerBase):
    type: Literal["image"] = "image"
    src: str
    fit: Literal["cover", "contain", "fill"] = "cover"
    lut: str | None = None  # asset id of an imported .cube LUT


class CodeLayer(LayerBase):
    type: Literal["code"] = "code"
    value: str
    language: str = "text"
    theme: str = "monokai"
    frame: Literal["none", "macos", "windows"] = "none"
    title: str | None = None
    highlight_lines: list[int | str] = Field(default_factory=list)
    diff: bool = False
    font: str = "JetBrains Mono"
    font_size: int = Field(28, ge=8, le=120)
    line_height: float = Field(1.5, ge=1, le=3)
    line_numbers: bool = True
    padding: int = Field(28, ge=0, le=200)
    radius: float = Field(16, ge=0, le=200)
    carousel: bool = False
    background: str | None = None  # defaults to the Pygments theme background


class ShapeLayer(LayerBase):
    type: Literal["shape"] = "shape"
    kind: Literal["rect", "ellipse", "line", "path"] = "rect"
    fill: Fill | None = "#ffffff"
    radius: float = Field(0, ge=0, le=2000)
    d: str | None = None  # SVG path data for kind="path"
    viewbox: tuple[float, float, float, float] | None = None


class QRLayer(LayerBase):
    type: Literal["qr"] = "qr"
    value: str
    fg: str = "#000000"
    bg: str = "#ffffff"
    border: int = Field(2, ge=0, le=16)
    error_correction: Literal["L", "M", "Q", "H"] = "M"


class DataPoint(Strict):
    label: str
    value: float


class ChartLayer(LayerBase):
    type: Literal["chart"] = "chart"
    kind: Literal["bar", "line", "pie", "donut"] = "bar"
    data: list[DataPoint] | str  # str: JSON list or "label:value,label:value" (variables)
    colors: list[str] = Field(
        default_factory=lambda: ["#38bdf8", "#a78bfa", "#f472b6", "#fbbf24", "#34d399", "#fb7185"]
    )
    font: str = "Inter"
    font_size: int = Field(24, ge=8, le=120)
    text_color: str = "#e2e8f0"
    show_values: bool = True


class TableLayer(LayerBase):
    type: Literal["table"] = "table"
    columns: list[str] | str
    rows: list[list[str]] | str  # str: JSON array of arrays or CSV text (variables)
    font: str = "Inter"
    font_size: int = Field(26, ge=8, le=120)
    color: str = "#e2e8f0"
    header_color: str = "#ffffff"
    header_background: str = "#1e293b"
    stripe_background: str = "rgba(255,255,255,0.04)"
    border_color: str = "rgba(255,255,255,0.15)"
    padding: int = Field(12, ge=0, le=100)


Layer = Annotated[
    BackgroundLayer
    | TextLayer
    | CaptionLayer
    | ImageLayer
    | CodeLayer
    | ShapeLayer
    | QRLayer
    | ChartLayer
    | TableLayer,
    Field(discriminator="type"),
]
LAYER_ADAPTER: TypeAdapter[Any] = TypeAdapter(Layer)


# --------------------------------------------------------------------------- preset
class VarSpec(Strict):
    type: Literal["string", "number", "bool", "image", "color"] = "string"
    required: bool = False
    default: Any = None
    max: float | None = None
    min: float | None = None
    enum: list[Any] | None = None
    description: str | None = None


class BrandKit(Strict):
    colors: dict[str, str] = Field(default_factory=dict)
    fonts: dict[str, str] = Field(default_factory=dict)
    logo: str | None = None


class SafeZone(Strict):
    top: int = Field(0, ge=0)
    right: int = Field(0, ge=0)
    bottom: int = Field(0, ge=0)
    left: int = Field(0, ge=0)
    enforce: bool = False  # true: layers outside the zone fail instead of warn
    show: bool = False  # draw a guide in /preview only


class Canvas(Strict):
    width: int
    height: int
    background: Fill = "#000000"

    @model_validator(mode="after")
    def _size_allowed(self) -> Canvas:
        if (self.width, self.height) not in ALLOWED_SIZES:
            allowed = ", ".join(f"{w}x{h}" for w, h in sorted(ALLOWED_SIZES))
            raise ValueError(f"canvas must be one of: {allowed}")
        return self


class Preset(Strict):
    name: str
    version: int = Field(1, ge=1)
    description: str | None = None
    canvas: Canvas
    variables: dict[str, VarSpec] = Field(default_factory=dict)
    brand: BrandKit | None = None
    safe_zone: SafeZone | None = None
    layers: list[Layer] = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def _name_ok(cls, v: str) -> str:
        if not NAME_RE.match(v):
            raise ValueError("name must match ^[a-z0-9][a-z0-9_-]{0,62}$")
        return v

    @field_validator("variables")
    @classmethod
    def _var_names(cls, v: dict[str, VarSpec]) -> dict[str, VarSpec]:
        for k in v:
            if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", k):
                raise ValueError(f"invalid variable name: {k!r}")
        return v

    @model_validator(mode="after")
    def _unique_ids(self) -> Preset:
        seen: set[str] = set()
        for i, layer in enumerate(self.layers):
            if layer.locked and not layer.id:
                raise ValueError(f"layers[{i}]: locked layers need an id")
            if layer.id:
                if layer.id in seen:
                    raise ValueError(f"duplicate layer id: {layer.id}")
                seen.add(layer.id)
        return self


def preset_json_schema() -> dict[str, Any]:
    return Preset.model_json_schema()

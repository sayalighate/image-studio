"""Turns resolved layers into one self-contained HTML document plus its resources."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape
from markupsafe import Markup, escape

from app.core.config import ROOT
from app.core.errors import ValidationFailed
from app.core.models import (
    BackgroundLayer,
    CaptionLayer,
    ChartLayer,
    CodeLayer,
    ImageLayer,
    Preset,
    QRLayer,
    ShapeLayer,
    TableLayer,
    TextLayer,
)
from app.renderer import code as codemod
from app.renderer import css, graphics
from app.renderer.fonts import FontRegistry

HOST = "http://studio.local"
FRAME_H = 56
EMOJI_STACK = "'Noto Color Emoji','Apple Color Emoji','Segoe UI Emoji'"
_env = Environment(
    loader=FileSystemLoader(str(ROOT / "templates")),
    autoescape=select_autoescape(["html", "j2"], default_for_string=True, default=True),
    undefined=StrictUndefined,
)


@dataclass
class Resource:
    mime: str
    data: bytes | None = None
    path: Path | None = None

    def read(self) -> bytes:
        return self.data if self.data is not None else (self.path.read_bytes() if self.path else b"")


@dataclass
class ImageData:
    data: bytes
    mime: str


@dataclass
class HtmlDocument:
    html: str
    width: int
    height: int
    resources: dict[str, Resource] = field(default_factory=dict)
    fields: dict[int, dict[str, str]] = field(default_factory=dict)  # idx -> {kind: field path}
    warnings: list[dict[str, str | None]] = field(default_factory=list)

    def content_hash(self) -> str:
        h = hashlib.sha256(self.html.encode())
        for key in sorted(self.resources):
            h.update(key.encode())
            r = self.resources[key]
            h.update(hashlib.sha256(r.read()).digest() if r.path is None else str(r.path).encode())
            if r.path is not None:
                h.update(str(r.path.stat().st_size).encode())
        return h.hexdigest()


def _px(v: float) -> str:
    return f"{css.num(v)}px"


class Builder:
    def __init__(self, preset: Preset, fonts: FontRegistry, images: dict[int, ImageData]) -> None:
        self.preset = preset
        self.fonts = fonts
        self.images = images
        self.resources: dict[str, Resource] = {}
        self.families: dict[str, set[str]] = {}  # family -> text sample
        self.fields: dict[int, dict[str, str]] = {}
        self.warnings: list[dict[str, str | None]] = []

    # -------------------------------------------------------------- helpers
    def _use_font(self, family: str, text: str, field_name: str) -> str:
        missing = self.fonts.missing_glyphs(family, text, field_name)
        if missing:
            shown = " ".join(f"U+{ord(c):04X}" for c in missing[:8])
            raise ValidationFailed(
                f"font '{family}' has no glyph for: {''.join(missing[:8])!r} ({shown}). "
                "Upload a font that covers these characters; text is never dropped or substituted.",
                field_name,
                code="missing_glyph",
            )
        canonical = self.fonts.faces_for(family, field_name)[0].family
        self.families.setdefault(canonical, set()).update(text[:200])
        return canonical

    def _image_url(self, idx: int) -> str:
        img = self.images[idx]
        key = f"/r/{hashlib.sha256(img.data).hexdigest()[:20]}"
        self.resources[key] = Resource(img.mime, data=img.data)
        return HOST + key

    def _outer(self, layer: Any, idx: int, *, shadow: bool = True) -> str:
        x, y, w, h = layer.box
        f = f"layers[{idx}]"
        parts = [f"left:{_px(x)}", f"top:{_px(y)}", f"width:{_px(w)}", f"height:{_px(h)}"]
        if layer.opacity != 1:
            parts.append(f"opacity:{css.num(layer.opacity)}")
        if layer.rotation:
            parts.append(f"transform:rotate({css.num(layer.rotation)}deg)")
        flt = css.filters(layer.filters)
        if flt:
            parts.append(f"filter:{flt}")
        if shadow:
            bs = css.box_shadow(layer.shadow, layer.outline, f)
            if bs:
                parts.append(f"box-shadow:{bs}")
        mask = css.mask_css(layer.mask)
        radius = ""
        if layer.mask and layer.mask.shape in {"rounded", "circle", "ellipse"}:
            radius = (
                f"border-radius:{_px(layer.mask.radius)};" if layer.mask.shape == "rounded" else "border-radius:50%;"
            )
        elif layer.mask:
            parts.append(mask.rstrip(";"))
        return ";".join(parts) + ";" + radius

    def _inner_mask(self, layer: Any) -> str:
        if layer.mask and layer.mask.shape in {"rounded", "circle", "ellipse"}:
            return css.mask_css(layer.mask)
        return ""

    # -------------------------------------------------------------- layers
    def text(self, layer: TextLayer, idx: int) -> dict[str, Any]:
        f = f"layers[{idx}]"
        sample = layer.value.upper() if layer.transform == "uppercase" else layer.value
        family = self._use_font(layer.font, sample, f"{f}.font")
        lo, hi = (layer.size, layer.size) if isinstance(layer.size, int) else layer.size
        is_caption = isinstance(layer, CaptionLayer)
        fit = [
            f"font-family:'{family}',{EMOJI_STACK}",
            f"font-weight:{layer.weight}",
            f"font-style:{'italic' if layer.italic else 'normal'}",
            f"text-transform:{layer.transform}",
            f"color:{css.color(layer.color, f'{f}.color')}",
            f"text-align:{layer.align}",
            f"line-height:{css.num(layer.line_height)}",
            f"letter-spacing:{_px(layer.letter_spacing)}",
            f"font-size:{hi}px",
        ]
        if layer.outline and layer.outline.width:
            fit.append(
                f"-webkit-text-stroke:{_px(layer.outline.width)} "
                f"{css.color(layer.outline.color, f'{f}.outline')};paint-order:stroke fill"
            )
        ts = css.text_shadow(layer.shadow, f)
        if ts:
            fit.append(f"text-shadow:{ts}")
        justify = {"top": "flex-start", "middle": "center", "bottom": "flex-end"}[layer.valign]
        inner = "display:flex;" + self._inner_mask(layer)
        if isinstance(layer, CaptionLayer):
            inner += (
                f"background:{css.fill(layer.background, f'{f}.background')};"
                f"padding:{_px(layer.padding)};border-radius:{_px(layer.radius)};"
            )
        self.fields[idx] = {"text": f"{f}.value"}
        return {
            "kind": "caption" if is_caption else "text",
            "idx": idx,
            "outer": self._outer(layer, idx, shadow=is_caption),
            "inner": inner,
            "slot": f"justify-content:{justify}",
            "fit": ";".join(fit),
            "min": lo,
            "max": hi,
            "text": layer.value,
        }

    def image(self, layer: ImageLayer, idx: int) -> dict[str, Any]:
        f = f"layers[{idx}]"
        return {
            "kind": "image",
            "idx": idx,
            "outer": self._outer(layer, idx),
            "inner": self._inner_mask(layer),
            "img": self._image_url(idx),
            "img_style": f"width:100%;height:100%;object-fit:{layer.fit}",
            "field": f,
        }

    def background(self, layer: BackgroundLayer, idx: int) -> dict[str, Any]:
        f = f"layers[{idx}]"
        fill = css.fill(layer.fill, f"{f}.fill") if layer.fill is not None else "transparent"
        outer = f"left:0;top:0;width:{self.preset.canvas.width}px;height:{self.preset.canvas.height}px;"
        flt = css.filters(layer.filters)
        if flt:
            outer += f"filter:{flt};"
        if layer.opacity != 1:
            outer += f"opacity:{css.num(layer.opacity)};"
        d: dict[str, Any] = {
            "kind": "background",
            "idx": idx,
            "outer": outer,
            "inner": f"background:{fill}",
            "img": None,
        }
        if idx in self.images:
            d["img"] = self._image_url(idx)
            d["img_style"] = f"width:100%;height:100%;object-fit:{layer.fit}"
        return d

    def code(self, layer: CodeLayer, idx: int, line_range: tuple[int, int] | None) -> dict[str, Any]:
        f = f"layers[{idx}]"
        family = self._use_font(layer.font, layer.value, f"{f}.font")
        theme = codemod.theme_info(layer.theme)
        lines = codemod.build_lines(layer, f)
        total = len(lines)
        shown = lines[line_range[0] : line_range[1]] if line_range else lines
        bg = css.color(layer.background, f"{f}.background") if layer.background else theme.background
        hl_bg = "rgba(255,255,255,.10)" if theme.dark else "rgba(0,0,0,.07)"
        lp = codemod.line_px(layer.font_size, layer.line_height)
        pad = layer.padding
        digits = len(str(total))
        header = FRAME_H if layer.frame != "none" else 0
        out_lines = []
        for ln in shown:
            style = f"height:{lp}px;line-height:{lp}px;margin:0 -{pad}px;padding:0 {pad}px;"
            if ln.highlighted:
                style += f"background:{hl_bg};"
            if layer.diff and ln.marker == "+":
                style += "background:rgba(46,160,67,.28);"
            elif layer.diff and ln.marker == "-":
                style += "background:rgba(248,81,73,.28);"
            out_lines.append({"style": style, "number": ln.number, "marker": ln.marker, "html": ln.html})
        bar = Markup("")
        bar_style = ""
        if layer.frame != "none":
            title = escape(layer.title or "")
            muted = "rgba(255,255,255,.55)" if theme.dark else "rgba(0,0,0,.5)"
            bar_style = (
                f"height:{FRAME_H}px;flex:none;display:flex;align-items:center;padding:0 22px;"
                f"background:rgba(0,0,0,{'.25' if theme.dark else '.06'});color:{muted};"
                f"font:500 22px '{family}',{EMOJI_STACK};"
            )
            if layer.frame == "macos":
                dots = "".join(
                    f'<span style="width:16px;height:16px;border-radius:50%;background:{c};'
                    f'margin-right:10px;display:inline-block"></span>'
                    for c in ("#ff5f56", "#ffbd2e", "#27c93f")
                )
                bar = Markup(  # noqa: S704 - constants + escaped title
                    f'{dots}<span style="flex:1;text-align:center;margin-right:78px">{title}</span>'
                )
            else:
                ctl = (
                    '<svg width="84" height="16" viewBox="0 0 84 16" fill="none" stroke="currentColor" '
                    'stroke-width="2"><path d="M2 8h12"/><rect x="34" y="2" width="12" height="12"/>'
                    '<path d="M68 2l12 12M80 2L68 14"/></svg>'
                )
                bar = Markup(  # noqa: S704
                    f'<span style="flex:1">{title}</span>{ctl}'
                )
        self.fields[idx] = {"code": f"{f}.value"}
        fg = theme.foreground
        return {
            "kind": "code",
            "idx": idx,
            "frame": layer.frame,
            "outer": self._outer(layer, idx),
            "inner": (
                f"display:flex;flex-direction:column;overflow:hidden;background:{bg};"
                f"border-radius:{_px(layer.radius)};" + self._inner_mask(layer)
            ),
            "bar": bar,
            "bar_style": bar_style,
            "body_style": (
                f"padding:{pad}px;font-family:'{family}',{EMOJI_STACK};font-size:{layer.font_size}px;color:{fg};"
            ),
            "lines": out_lines,
            "line_numbers": layer.line_numbers,
            "diff": layer.diff,
            "no_style": f"width:{digits + 1}ch;margin-right:1.6ch",
            "header": header,
        }

    def shape(self, layer: ShapeLayer, idx: int) -> dict[str, Any]:
        f = f"layers[{idx}]"
        w, h = layer.box[2], layer.box[3]
        base: dict[str, Any] = {
            "kind": "shape",
            "idx": idx,
            "outer": self._outer(layer, idx),
            "svg": Markup(""),
        }
        fill = layer.fill if layer.fill is not None else "transparent"
        if layer.kind in {"rect", "ellipse"}:
            radius = "50%" if layer.kind == "ellipse" else _px(layer.radius)
            # the outer box carries shadow and outline, so it needs the same rounding as the fill
            base["outer"] += f"border-radius:{radius};"
            base["inner"] = f"background:{css.fill(fill, f'{f}.fill')};border-radius:{radius};" + self._inner_mask(
                layer
            )
        elif layer.kind == "line":
            base["inner"] = ""
            thickness = layer.outline.width if layer.outline and layer.outline.width else 4
            base["svg"] = graphics.line_svg(css.solid_color(fill, f"{f}.fill"), thickness, w, h, f)
            base["outer"] = self._outer(layer.model_copy(update={"outline": None}), idx)
        else:
            if not layer.d:
                raise ValidationFailed("path shapes need 'd'", f"{f}.d")
            base["inner"] = ""
            base["svg"] = graphics.path_svg(layer.d, css.solid_color(fill, f"{f}.fill"), w, h, layer.viewbox, f"{f}.d")
        return base

    def qr(self, layer: QRLayer, idx: int) -> dict[str, Any]:
        f = f"layers[{idx}]"
        svg = graphics.qr_svg(layer.value, layer.fg, layer.bg, layer.border, layer.error_correction, f"{f}.value")
        return {
            "kind": "qr",
            "idx": idx,
            "outer": self._outer(layer, idx),
            "inner": self._inner_mask(layer),
            "svg": svg,
        }

    def chart(self, layer: ChartLayer, idx: int) -> dict[str, Any]:
        f = f"layers[{idx}]"
        family = self._use_font(layer.font, "0123456789.-", f"{f}.font")
        pts = graphics.parse_points(layer.data, f"{f}.data")
        self._use_font(layer.font, "".join(p.label for p in pts), f"{f}.data")
        svg = graphics.chart_svg(
            layer.kind, pts, layer.colors, f"{family}", layer.font_size, layer.text_color,
            layer.show_values, layer.box[2], layer.box[3], f,
        )  # fmt: skip
        return {
            "kind": "chart",
            "idx": idx,
            "outer": self._outer(layer, idx),
            "inner": self._inner_mask(layer),
            "svg": svg,
        }

    def table(self, layer: TableLayer, idx: int) -> dict[str, Any]:
        f = f"layers[{idx}]"
        cols, rows = graphics.parse_table(layer.columns, layer.rows, f"{f}.rows")
        sample = "".join(cols) + "".join("".join(r) for r in rows)
        family = self._use_font(layer.font, sample, f"{f}.rows")

        def c(v: str, n: str) -> str:
            return css.color(v, f"{f}.{n}")

        b = c(layer.border_color, "border_color")
        pad = _px(layer.padding)
        self.fields[idx] = {"table": f"{f}.rows"}
        return {
            "kind": "table",
            "idx": idx,
            "outer": self._outer(layer, idx),
            "inner": "overflow:hidden;" + self._inner_mask(layer),
            "table_style": (
                f"width:100%;table-layout:fixed;border-collapse:collapse;"
                f"font-family:'{family}',{EMOJI_STACK};font-size:{layer.font_size}px;"
                f"color:{c(layer.color, 'color')}"
            ),
            "th_style": (
                f"padding:{pad};text-align:left;font-weight:700;border-bottom:2px solid {b};"
                f"background:{c(layer.header_background, 'header_background')};"
                f"color:{c(layer.header_color, 'header_color')};overflow-wrap:anywhere"
            ),
            "td_style": f"padding:{pad};border-bottom:1px solid {b};overflow-wrap:anywhere",
            "columns": cols,
            "rows": [
                {
                    "cells": r,
                    "style": f"background:{c(layer.stripe_background, 'stripe_background')}" if i % 2 else "",
                }
                for i, r in enumerate(rows)
            ],
        }

    # -------------------------------------------------------------- document
    def font_faces(self) -> list[dict[str, Any]]:
        wanted = set(self.families)
        if any(f.family == "Noto Color Emoji" for f in self.fonts.faces()):
            wanted.add("Noto Color Emoji")
        out = []
        for family in sorted(wanted):
            for face in self.fonts.faces_for(family):
                key = f"/fonts/{face.id}.{face.ext}"
                self.resources[key] = Resource(face.mime, path=face.path)
                out.append(
                    {"family": face.family, "url": HOST + key, "wmin": face.wmin,
                     "wmax": face.wmax, "italic": face.italic}
                )  # fmt: skip
        return out

    def check_layout(self, idx: int, layer: Any) -> None:
        pz = self.preset.safe_zone
        cw, ch = self.preset.canvas.width, self.preset.canvas.height
        x, y, w, h = layer.box
        f = f"layers[{idx}].box"
        if layer.type == "background" or layer.bleed:
            return
        if x < 0 or y < 0 or x + w > cw or y + h > ch:
            self.warnings.append({"code": "outside_canvas", "message": "layer extends beyond the canvas", "field": f})
        if pz and (x < pz.left or y < pz.top or x + w > cw - pz.right or y + h > ch - pz.bottom):
            if pz.enforce:
                raise ValidationFailed("layer is outside the safe zone", f, code="outside_safe_zone")
            self.warnings.append(
                {
                    "code": "outside_safe_zone",
                    "message": "layer is outside the safe zone",
                    "field": f,
                }
            )

    def build(
        self,
        layers: list[Any],
        *,
        code_slice: tuple[int, int] | None = None,
        guides: bool = False,
    ) -> HtmlDocument:
        ctx: list[dict[str, Any]] = []
        for i, layer in enumerate(layers):
            if not layer.visible:
                continue
            self.check_layout(i, layer)
            match layer:
                case BackgroundLayer():
                    ctx.append(self.background(layer, i))
                case CaptionLayer() | TextLayer():
                    ctx.append(self.text(layer, i))
                case ImageLayer():
                    ctx.append(self.image(layer, i))
                case CodeLayer():
                    ctx.append(self.code(layer, i, code_slice if layer.carousel else None))
                case ShapeLayer():
                    ctx.append(self.shape(layer, i))
                case QRLayer():
                    ctx.append(self.qr(layer, i))
                case ChartLayer():
                    ctx.append(self.chart(layer, i))
                case TableLayer():
                    ctx.append(self.table(layer, i))
        pz = self.preset.safe_zone
        guide = None
        if guides and pz and pz.show:
            guide = {"left": pz.left, "top": pz.top, "right": pz.right, "bottom": pz.bottom}
        faces = self.font_faces()
        cfg = {
            "fonts": [
                {
                    "spec": f"400 32px '{fc['family']}'",
                    "text": "".join(sorted(self.families.get(fc["family"], ())))[:200] or "a",
                }
                for fc in faces
            ]
        }
        canvas_bg = css.fill(self.preset.canvas.background, "canvas.background")
        html = _env.get_template("render.html.j2").render(
            width=self.preset.canvas.width,
            height=self.preset.canvas.height,
            canvas_bg=canvas_bg,
            font_faces=faces,
            layers=ctx,
            guide=guide,
            cfg=cfg,
        )
        return HtmlDocument(
            html, self.preset.canvas.width, self.preset.canvas.height,
            self.resources, self.fields, self.warnings,
        )  # fmt: skip

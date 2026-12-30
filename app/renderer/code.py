"""Code layer: Pygments tokenisation to escaped, inline-styled lines."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from markupsafe import Markup, escape
from pygments.lexers import get_lexer_by_name
from pygments.style import Style
from pygments.styles import get_all_styles, get_style_by_name
from pygments.token import Token, _TokenType
from pygments.util import ClassNotFound

from app.core.errors import ValidationFailed
from app.core.models import CodeLayer

MAX_LINES = 2000
MAX_CHARS = 200_000


@dataclass(frozen=True)
class CodeLine:
    number: int
    marker: str  # "", "+", "-"
    html: Markup
    highlighted: bool


@dataclass(frozen=True)
class ThemeInfo:
    background: str
    foreground: str
    dark: bool


def available_themes() -> list[str]:
    return sorted(get_all_styles())


@lru_cache(maxsize=64)
def _style(name: str) -> type[Style]:
    try:
        style: type[Style] = get_style_by_name(name)
        return style
    except ClassNotFound as e:
        raise ValidationFailed(
            f"unknown code theme '{name}'. Available: {', '.join(available_themes())}",
            code="unknown_theme",
        ) from e


def _luma(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        r, g, b = (int(h[i : i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return 0.0
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def theme_info(name: str) -> ThemeInfo:
    style = _style(name)
    bg = style.background_color or "#ffffff"
    if not bg.startswith("#"):
        bg = "#ffffff"
    dark = _luma(bg) < 128
    fg = style.style_for_token(Token.Text).get("color") or style.style_for_token(Token).get("color")
    return ThemeInfo(bg, f"#{fg}" if fg else ("#f8f8f2" if dark else "#1f2328"), dark)


def parse_highlight(spec: list[int | str], total: int, field: str) -> set[int]:
    out: set[int] = set()
    for item in spec:
        if isinstance(item, str) and not item.strip():
            continue  # an empty optional {{variable}}
        try:
            if isinstance(item, int):
                lo = hi = item
            else:
                a, _, b = str(item).strip().partition("-")
                lo = int(a)
                hi = int(b) if b else lo
        except ValueError as e:
            raise ValidationFailed(f"invalid highlight entry {item!r}", field) from e
        if lo < 1 or hi < lo or hi > total:
            raise ValidationFailed(f"highlight {item!r} is outside the code (1-{total})", field, code="bad_highlight")
        out.update(range(lo, hi + 1))
    return out


def _lexer(language: str, field: str):  # type: ignore[no-untyped-def]
    try:
        return get_lexer_by_name(language or "text", stripnl=False, ensurenl=False)
    except ClassNotFound as e:
        raise ValidationFailed(f"unknown language '{language}'", field, code="unknown_language") from e


def _span_style(style: type[Style], ttype: _TokenType) -> str:
    s = style.style_for_token(ttype)
    parts = []
    if s["color"]:
        parts.append(f"color:#{s['color']}")
    if s["bold"]:
        parts.append("font-weight:700")
    if s["italic"]:
        parts.append("font-style:italic")
    if s["underline"]:
        parts.append("text-decoration:underline")
    return ";".join(parts)


def build_lines(layer: CodeLayer, field: str) -> list[CodeLine]:
    text = layer.value.replace("\r\n", "\n").replace("\r", "\n").expandtabs(4)
    if len(text) > MAX_CHARS:
        raise ValidationFailed("code is too long", f"{field}.value")
    raw_lines = text.split("\n")
    if len(raw_lines) > 1 and raw_lines[-1] == "":
        raw_lines.pop()
    if len(raw_lines) > MAX_LINES:
        raise ValidationFailed(f"code has more than {MAX_LINES} lines", f"{field}.value")

    markers = [""] * len(raw_lines)
    body = raw_lines
    if layer.diff:
        non_empty = [ln for ln in raw_lines if ln]
        strip_space = bool(non_empty) and all(ln[0] in "+- " for ln in non_empty)
        body = []
        for i, ln in enumerate(raw_lines):
            if ln[:1] in {"+", "-"} and not ln.startswith(("+++", "---")):
                markers[i] = ln[0]
                body.append(ln[1:])
            elif strip_space and ln.startswith(" "):
                body.append(ln[1:])
            else:
                body.append(ln)

    highlight = parse_highlight(layer.highlight_lines, len(raw_lines), f"{field}.highlight_lines")
    style = _style(layer.theme)
    lexer = _lexer(layer.language, f"{field}.language")
    lines_html: list[list[str]] = [[]]
    for ttype, value in lexer.get_tokens("\n".join(body)):
        css_style = _span_style(style, ttype)
        parts = value.split("\n")
        for j, part in enumerate(parts):
            if j > 0:
                lines_html.append([])
            if part:
                esc = escape(part)
                lines_html[-1].append(f'<span style="{css_style}">{esc}</span>' if css_style else str(esc))
    out = []
    for i in range(len(raw_lines)):
        html = "".join(lines_html[i]) if i < len(lines_html) else ""
        out.append(CodeLine(i + 1, markers[i], Markup(html), (i + 1) in highlight))  # noqa: S704
    return out


def capacity(box_h: int, header: int, padding: int, font_size: int, line_height: float) -> int:
    px = line_px(font_size, line_height)
    return max(1, (box_h - header - 2 * padding) // px)


def line_px(font_size: int, line_height: float) -> int:
    return round(font_size * line_height)

"""SVG builders for QR codes, charts and path shapes. All text is escaped; numbers are formatted."""

from __future__ import annotations

import csv
import io
import json
import math
import re

import qrcode
from markupsafe import Markup, escape
from qrcode.constants import ERROR_CORRECT_H, ERROR_CORRECT_L, ERROR_CORRECT_M, ERROR_CORRECT_Q
from qrcode.exceptions import DataOverflowError

from app.core.errors import ValidationFailed
from app.core.models import DataPoint
from app.renderer import css

_PATH_OK = re.compile(r"^[MmLlHhVvCcSsQqTtAaZz0-9eE+\-., \t\r\n]{1,20000}$")
_EC = {"L": ERROR_CORRECT_L, "M": ERROR_CORRECT_M, "Q": ERROR_CORRECT_Q, "H": ERROR_CORRECT_H}
MAX_POINTS = 24


def _n(v: float) -> str:
    return css.num(v)


def qr_svg(value: str, fg: str, bg: str, border: int, ec: str, field: str) -> Markup:
    if not value:
        raise ValidationFailed("QR value must not be empty", field)
    qr = qrcode.QRCode(error_correction=_EC[ec], border=0, box_size=1)
    qr.add_data(value)
    try:
        qr.make(fit=True)
    except (DataOverflowError, ValueError) as e:
        raise ValidationFailed("QR content is too long", field) from e
    matrix = qr.get_matrix()
    n = len(matrix)
    total = n + 2 * border
    cmds = []
    for y, row in enumerate(matrix):
        x = 0
        while x < n:
            if row[x]:
                start = x
                while x < n and row[x]:
                    x += 1
                cmds.append(f"M{start + border} {y + border}h{x - start}v1h-{x - start}z")
            else:
                x += 1
    return Markup(  # noqa: S704 - colors validated, path numeric
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'width="100%" height="100%" preserveAspectRatio="xMidYMid meet" '
        f'shape-rendering="crispEdges"><rect width="{total}" height="{total}" '
        f'fill="{css.color(bg, field)}"/><path d="{"".join(cmds)}" fill="{css.color(fg, field)}"/></svg>'
    )


def path_svg(
    d: str, fill: str, w: int, h: int, viewbox: tuple[float, float, float, float] | None, field: str
) -> Markup:
    if not _PATH_OK.match(d):
        raise ValidationFailed("path data contains unsupported characters", field)
    vb = viewbox or (0, 0, w, h)
    return Markup(  # noqa: S704 - path whitelisted, numbers formatted
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{" ".join(_n(v) for v in vb)}" '
        f'width="100%" height="100%" preserveAspectRatio="none">'
        f'<path d="{escape(d)}" fill="{css.color(fill, field)}"/></svg>'
    )


def line_svg(color: str, thickness: float, w: int, h: int, field: str) -> Markup:
    return Markup(  # noqa: S704
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="100%" height="100%">'
        f'<line x1="0" y1="{_n(h / 2)}" x2="{w}" y2="{_n(h / 2)}" stroke="{css.color(color, field)}" '
        f'stroke-width="{_n(thickness)}" stroke-linecap="round"/></svg>'
    )


# --------------------------------------------------------------------------- data parsing
def parse_points(data: list[DataPoint] | str, field: str) -> list[DataPoint]:
    if isinstance(data, list):
        pts = data
    else:
        text = data.strip()
        try:
            if text.startswith("["):
                raw = json.loads(text)
                pts = [
                    DataPoint(label=str(r["label"]), value=float(r["value"]))
                    if isinstance(r, dict)
                    else DataPoint(label=str(i + 1), value=float(r))
                    for i, r in enumerate(raw)
                ]
            else:
                pts = []
                for part in filter(None, (p.strip() for p in text.split(","))):
                    label, _, val = part.rpartition(":")
                    pts.append(DataPoint(label=label or str(len(pts) + 1), value=float(val)))
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as e:
            raise ValidationFailed(f"cannot parse chart data: {e}", field) from e
    if not pts:
        raise ValidationFailed("chart needs at least one data point", field)
    if len(pts) > MAX_POINTS:
        raise ValidationFailed(f"chart supports at most {MAX_POINTS} data points", field)
    return pts


def parse_table(columns: list[str] | str, rows: list[list[str]] | str, field: str) -> tuple[list[str], list[list[str]]]:
    try:
        cols = (
            columns
            if isinstance(columns, list)
            else (json.loads(columns) if columns.strip().startswith("[") else
                  next(csv.reader(io.StringIO(columns))))
        )  # fmt: skip
        if isinstance(rows, list):
            body = rows
        elif rows.strip().startswith("["):
            body = json.loads(rows)
        else:
            body = list(csv.reader(io.StringIO(rows.strip())))
    except (ValueError, StopIteration) as e:
        raise ValidationFailed(f"cannot parse table data: {e}", field) from e
    cols = [str(c) for c in cols]
    body = [[str(c) for c in r] for r in body]
    if not cols:
        raise ValidationFailed("table needs at least one column", field)
    if len(body) > 200:
        raise ValidationFailed("table supports at most 200 rows", field)
    for i, r in enumerate(body):
        if len(r) != len(cols):
            raise ValidationFailed(f"row {i + 1} has {len(r)} cells, expected {len(cols)}", f"{field}[{i}]")
    return cols, body


# --------------------------------------------------------------------------- charts
def _fmt(v: float) -> str:
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return s or "0"


def chart_svg(
    kind: str,
    pts: list[DataPoint],
    colors: list[str],
    font: str,
    font_size: int,
    text_color: str,
    show_values: bool,
    w: int,
    h: int,
    field: str,
) -> Markup:
    cols = [css.color(c, field) for c in colors] or ["#38bdf8"]
    tc = css.color(text_color, field)
    fs = font_size
    out: list[str] = []
    style = f'font-family="{escape(font)}" font-size="{fs}" fill="{tc}"'
    if kind in {"bar", "line"}:
        top, bottom, left, right = fs * 2, fs * 2.2, fs, fs
        pw, ph = w - left - right, h - top - bottom
        vmax = max((p.value for p in pts), default=1.0)
        vmin = min(0.0, min(p.value for p in pts))
        span = (vmax - vmin) or 1.0
        slot = pw / len(pts)

        def y_of(v: float) -> float:
            return top + ph * (1 - (v - vmin) / span)

        base = y_of(0.0)
        out.append(
            f'<line x1="{_n(left)}" y1="{_n(base)}" x2="{_n(left + pw)}" y2="{_n(base)}" '
            f'stroke="{tc}" stroke-opacity="0.4"/>'
        )
        coords = []
        for i, p in enumerate(pts):
            cx = left + slot * (i + 0.5)
            col = cols[i % len(cols)]
            y = y_of(p.value)
            if kind == "bar":
                bw = slot * 0.6
                y0, hh = (y, base - y) if p.value >= 0 else (base, y - base)
                out.append(
                    f'<rect x="{_n(cx - bw / 2)}" y="{_n(y0)}" width="{_n(bw)}" '
                    f'height="{_n(max(hh, 0))}" rx="{_n(min(8, bw / 4))}" fill="{col}"/>'
                )
            else:
                coords.append((cx, y, col))
            if show_values:
                out.append(
                    f'<text x="{_n(cx)}" y="{_n(y - fs * 0.4)}" text-anchor="middle" {style}>'
                    f"{escape(_fmt(p.value))}</text>"
                )
            out.append(
                f'<text x="{_n(cx)}" y="{_n(h - fs * 0.6)}" text-anchor="middle" {style}>{escape(p.label)}</text>'
            )
        if kind == "line":
            pts_attr = " ".join(f"{_n(x)},{_n(y)}" for x, y, _ in coords)
            out.append(
                f'<polyline points="{pts_attr}" fill="none" stroke="{cols[0]}" '
                f'stroke-width="{_n(max(3, fs / 6))}" stroke-linejoin="round"/>'
            )
            for x, y, col in coords:
                out.append(f'<circle cx="{_n(x)}" cy="{_n(y)}" r="{_n(max(5, fs / 4))}" fill="{col}"/>')
    else:  # pie / donut
        total = sum(abs(p.value) for p in pts)
        if total == 0:
            raise ValidationFailed("pie data sums to zero", field)
        size = min(h, w * 0.5)
        r = size / 2 - 4
        cx, cy = size / 2, h / 2
        angle = -math.pi / 2
        donut = kind == "donut"
        rr = r * 0.775 if donut else r
        sw = r * 0.45
        for i, p in enumerate(pts):
            sweep = abs(p.value) / total * 2 * math.pi
            col = cols[i % len(cols)]
            if sweep >= 2 * math.pi - 1e-9:
                if donut:
                    out.append(
                        f'<circle cx="{_n(cx)}" cy="{_n(cy)}" r="{_n(rr)}" fill="none" '
                        f'stroke="{col}" stroke-width="{_n(sw)}"/>'
                    )
                else:
                    out.append(f'<circle cx="{_n(cx)}" cy="{_n(cy)}" r="{_n(r)}" fill="{col}"/>')
            else:
                x1, y1 = cx + rr * math.cos(angle), cy + rr * math.sin(angle)
                x2, y2 = cx + rr * math.cos(angle + sweep), cy + rr * math.sin(angle + sweep)
                large = 1 if sweep > math.pi else 0
                arc = f"A{_n(rr)} {_n(rr)} 0 {large} 1 {_n(x2)} {_n(y2)}"
                if donut:
                    out.append(
                        f'<path d="M{_n(x1)} {_n(y1)}{arc}" fill="none" stroke="{col}" stroke-width="{_n(sw)}"/>'
                    )
                else:
                    out.append(f'<path d="M{_n(cx)} {_n(cy)}L{_n(x1)} {_n(y1)}{arc}Z" fill="{col}"/>')
            angle += sweep
        lx = size + fs
        row_h = min(fs * 1.8, (h - fs) / len(pts))
        for i, p in enumerate(pts):
            y = fs + i * row_h
            out.append(
                f'<rect x="{_n(lx)}" y="{_n(y - fs * 0.8)}" width="{_n(fs * 0.8)}" '
                f'height="{_n(fs * 0.8)}" rx="3" fill="{cols[i % len(cols)]}"/>'
            )
            label = f"{p.label}: {_fmt(p.value)}" if show_values else p.label
            out.append(f'<text x="{_n(lx + fs * 1.2)}" y="{_n(y)}" {style}>{escape(label)}</text>')
    return Markup(  # noqa: S704 - every dynamic part is escaped or validated above
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">'
        + "".join(out)
        + "</svg>"
    )

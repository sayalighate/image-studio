"""Adobe/Resolve .cube 3D LUT parser."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.core.errors import ValidationFailed
from app.importers.report import ImportReport


@dataclass
class Lut:
    title: str
    size: int
    table: list[float]  # size**3 * 3 floats, red varies fastest
    report: ImportReport = field(default_factory=ImportReport)


def parse_cube(data: bytes) -> Lut:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise ValidationFailed("LUT must be UTF-8 text", "file") from e
    title = "lut"
    size = 0
    rows: list[float] = []
    report = ImportReport()
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        head = line.split(None, 1)[0].upper()
        if head == "TITLE":
            title = line.split(None, 1)[1].strip().strip('"') if " " in line else title
        elif head == "LUT_3D_SIZE":
            size = int(line.split()[1])
        elif head == "LUT_1D_SIZE":
            raise ValidationFailed("1D LUTs are not supported, use a 3D .cube", "file")
        elif head in {"DOMAIN_MIN", "DOMAIN_MAX"}:
            vals = [float(v) for v in line.split()[1:4]]
            expected = [0.0] * 3 if head == "DOMAIN_MIN" else [1.0] * 3
            if vals != expected:
                raise ValidationFailed(f"{head} other than 0..1 is not supported", "file")
        elif head[0].isalpha():
            report.unsupported(f"keyword {head}")
        else:
            try:
                parts = [float(p) for p in line.split()]
            except ValueError as e:
                raise ValidationFailed(f"bad LUT row: {line[:40]!r}", "file") from e
            if len(parts) != 3:
                raise ValidationFailed("LUT rows need three values", "file")
            rows.extend(parts)
    if not 2 <= size <= 65:
        raise ValidationFailed("LUT_3D_SIZE missing or out of range (2-65)", "file")
    if len(rows) != size**3 * 3:
        raise ValidationFailed(f"expected {size**3} LUT rows, found {len(rows) // 3}", "file", code="bad_lut")
    if any(v < 0 or v > 1 for v in rows):
        raise ValidationFailed("LUT values must be within 0..1", "file")
    return Lut(title, size, rows, report)

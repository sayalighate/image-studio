"""Font registry: bundled + uploaded fonts. Unknown fonts are errors, never substituted."""

from __future__ import annotations

import hashlib
import io
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from fontTools.ttLib import TTFont, TTLibError

from app.core.errors import ConflictError, UnsupportedMediaError, ValidationFailed
from app.core.files import check_size, sniff_font
from app.storage.db import Store

SAFE_FAMILY = re.compile(r"^[\w .\-]{1,64}$")
MIME = {"ttf": "font/ttf", "otf": "font/otf", "woff2": "font/woff2"}

_EMOJI_RANGES = (
    (0x1F000, 0x1FAFF), (0x2190, 0x21FF), (0x2300, 0x23FF), (0x2460, 0x24FF),
    (0x25A0, 0x27BF), (0x2900, 0x297F), (0x2B00, 0x2BFF), (0x3030, 0x3030),
    (0x303D, 0x303D), (0x3297, 0x3299), (0xA9, 0xA9), (0xAE, 0xAE), (0x203C, 0x203C),
    (0x2049, 0x2049), (0x2122, 0x2122), (0x2139, 0x2139), (0xE0020, 0xE007F),
)  # fmt: skip
_ALWAYS_OK = {0x0A, 0x0D, 0x09, 0x200D, 0xFE0F, 0xFE0E, 0x20E3, 0x200B, 0x00A0}


def is_emoji_like(ch: str) -> bool:
    cp = ord(ch)
    if cp in _ALWAYS_OK:
        return True
    if any(lo <= cp <= hi for lo, hi in _EMOJI_RANGES):
        return unicodedata.category(ch) in {"So", "Sk", "Mn", "Cf", "Sm"} or cp >= 0x1F000
    return False


@dataclass
class FontFace:
    id: str
    family: str
    path: Path
    ext: str
    wmin: int
    wmax: int
    italic: bool
    bundled: bool
    _cmap: set[int] | None = field(default=None, repr=False)

    @property
    def cmap(self) -> set[int]:
        if self._cmap is None:
            f = TTFont(io.BytesIO(self.path.read_bytes()), lazy=True)
            self._cmap = set(f.getBestCmap() or {})
        return self._cmap

    @property
    def mime(self) -> str:
        return MIME[self.ext]


def read_metadata(path: Path) -> tuple[str, int, int, bool]:
    try:
        f = TTFont(io.BytesIO(path.read_bytes()), lazy=True)
    except (TTLibError, OSError, ValueError, AssertionError) as e:
        raise UnsupportedMediaError(f"cannot parse font: {e}") from e
    try:
        names = f["name"]
        family = names.getBestFamilyName() or ""
        weight = int(f["OS/2"].usWeightClass) if "OS/2" in f else 400
        wmin = wmax = weight
        if "fvar" in f:
            for axis in f["fvar"].axes:
                if axis.axisTag == "wght":
                    wmin, wmax = int(axis.minValue), int(axis.maxValue)
        italic = bool("OS/2" in f and f["OS/2"].fsSelection & 1)
    except (KeyError, AttributeError, TTLibError) as e:
        raise UnsupportedMediaError(f"font is missing required tables: {e}") from e
    finally:
        f.close()
    if not SAFE_FAMILY.match(family):
        raise UnsupportedMediaError(f"unsupported font family name {family!r}")
    return family, wmin, wmax, italic


class FontRegistry:
    def __init__(self, bundled_dir: Path, user_dir: Path, store: Store | None) -> None:
        self.bundled_dir = bundled_dir
        self.user_dir = user_dir
        self.store = store
        self._faces: list[FontFace] = []
        self.reload()

    def reload(self) -> None:
        faces: list[FontFace] = []
        if self.bundled_dir.is_dir():
            for p in sorted(self.bundled_dir.iterdir()):
                ext = p.suffix.lower().lstrip(".")
                if ext not in MIME:
                    continue
                fam, wmin, wmax, it = read_metadata(p)
                faces.append(FontFace(f"b-{p.stem}", fam, p, ext, wmin, wmax, it, True))
        if self.store:
            for r in self.store.list_fonts():
                p = self.user_dir / r["filename"]
                if p.exists():
                    faces.append(
                        FontFace(
                            r["id"],
                            r["family"],
                            p,
                            r["ext"],
                            r["wmin"],
                            r["wmax"],
                            bool(r["italic"]),
                            False,
                        )
                    )
        self._faces = faces

    def families(self) -> list[str]:
        return sorted({f.family for f in self._faces}, key=str.lower)

    def faces(self) -> list[FontFace]:
        return list(self._faces)

    def faces_for(self, family: str, field_name: str | None = None) -> list[FontFace]:
        wanted = family.strip().lower()
        found = [f for f in self._faces if f.family.lower() == wanted]
        if not found:
            raise ValidationFailed(
                f"font '{family}' is not available (installed: {', '.join(self.families())}). "
                "Upload it via /v1/fonts; fonts are never substituted.",
                field_name,
                code="font_not_found",
            )
        return found

    def missing_glyphs(self, family: str, text: str, field_name: str | None = None) -> list[str]:
        faces = self.faces_for(family, field_name)
        cmap: set[int] = set()
        for f in faces:
            cmap |= f.cmap
        missing: list[str] = []
        for ch in dict.fromkeys(text):
            if ord(ch) in cmap or is_emoji_like(ch) or ch.isspace():
                continue
            missing.append(ch)
        return missing

    def add_upload(self, data: bytes, filename: str, max_bytes: int) -> FontFace:
        check_size(data, max_bytes)
        ext = sniff_font(data, filename)
        digest = hashlib.sha256(data).hexdigest()[:24]
        self.user_dir.mkdir(parents=True, exist_ok=True)
        dest = self.user_dir / f"{digest}.{ext}"
        tmp = dest.with_suffix(".tmp")
        tmp.write_bytes(data)
        try:
            family, wmin, wmax, italic = read_metadata(tmp)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        for f in self._faces:
            if f.bundled and f.family.lower() == family.lower():
                tmp.unlink(missing_ok=True)
                raise ConflictError(f"font family '{family}' is bundled and cannot be replaced")
        tmp.replace(dest)
        if self.store is None:
            raise RuntimeError("font uploads need a store")
        self.store.add_font(
            {"id": digest, "family": family, "wmin": wmin, "wmax": wmax,
             "italic": int(italic), "ext": ext, "filename": dest.name}
        )  # fmt: skip
        self.reload()
        return next(f for f in self._faces if f.id == digest)

"""Upload validation: size, magic bytes, dimensions. Never trusts extensions or headers."""

from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image, UnidentifiedImageError

from app.core.errors import PayloadTooLargeError, UnsupportedMediaError, ValidationFailed

IMAGE_FORMATS = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
FONT_MAGIC = {
    b"\x00\x01\x00\x00": "ttf",
    b"true": "ttf",
    b"OTTO": "otf",
    b"wOF2": "woff2",
}
FONT_EXTS = {".ttf", ".otf", ".woff2"}


@dataclass(frozen=True)
class ImageInfo:
    mime: str
    width: int
    height: int


def check_size(data: bytes, limit: int) -> None:
    if len(data) > limit:
        raise PayloadTooLargeError(f"file exceeds the {limit // (1024 * 1024)} MB limit", "file")
    if not data:
        raise ValidationFailed("file is empty", "file")


def sniff_image(data: bytes, max_px: int) -> ImageInfo:
    # Dimensions are checked explicitly from the header; Pillow's own global bomb limit stays untouched.
    try:
        with Image.open(io.BytesIO(data)) as im:
            fmt = im.format or ""
            w, h = im.size
            if fmt not in IMAGE_FORMATS:
                raise UnsupportedMediaError(f"image format {fmt or 'unknown'} is not supported")
            if w > max_px or h > max_px:
                raise ValidationFailed(f"image exceeds {max_px}x{max_px} pixels", "file")
            im.verify()
    except UnidentifiedImageError as e:
        raise UnsupportedMediaError("file is not a supported image (PNG, JPEG, WebP, SVG)") from e
    except Image.DecompressionBombError as e:
        raise ValidationFailed(f"image exceeds {max_px}x{max_px} pixels", "file") from e
    except OSError as e:
        raise ValidationFailed(f"corrupt image: {e}", "file") from e
    return ImageInfo(IMAGE_FORMATS[fmt], w, h)


def looks_like_svg(data: bytes) -> bool:
    head = data[:2048].lstrip(b"\xef\xbb\xbf").lstrip().lower()
    return head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in data[:4096].lower())


def sniff_font(data: bytes, filename: str) -> str:
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in FONT_EXTS:
        raise UnsupportedMediaError("font must be .ttf, .otf or .woff2")
    kind = FONT_MAGIC.get(data[:4])
    if kind is None or f".{kind}" != ext:
        raise UnsupportedMediaError("font content does not match its extension")
    return kind

"""Deterministic output encoders: PNG, JPEG, WebP, PDF, ZIP."""

from __future__ import annotations

import io
import zipfile

from PIL import Image

from app.core.errors import ValidationFailed

FORMATS = {
    "png": "image/png",
    "jpeg": "image/jpeg",
    "jpg": "image/jpeg",
    "webp": "image/webp",
    "pdf": "application/pdf",
    "zip": "application/zip",
}
EXT = {"png": "png", "jpeg": "jpg", "jpg": "jpg", "webp": "webp", "pdf": "pdf", "zip": "zip"}


def normalize_format(fmt: str) -> str:
    f = fmt.lower().strip()
    if f not in FORMATS:
        raise ValidationFailed(f"format must be one of {sorted(set(EXT))}", "format")
    return "jpeg" if f == "jpg" else f


def _rgb(png: bytes) -> Image.Image:
    with Image.open(io.BytesIO(png)) as im:
        im.load()
        return im.convert("RGB")


def encode_one(png: bytes, fmt: str, quality: int = 90) -> bytes:
    """Encode a rendered PNG as a single image in `fmt` (png, jpeg, webp, pdf)."""
    buf = io.BytesIO()
    if fmt == "png":
        return png
    if fmt == "jpeg":
        _rgb(png).save(buf, "JPEG", quality=quality, subsampling=0, optimize=False)
    elif fmt == "webp":
        _rgb(png).save(buf, "WEBP", quality=quality, method=4)
    elif fmt == "pdf":
        return encode_pdf([png])
    else:
        raise ValidationFailed(f"cannot encode a single image as {fmt}", "format")
    return buf.getvalue()


def encode_pdf(pngs: list[bytes]) -> bytes:
    images = [_rgb(p) for p in pngs]
    buf = io.BytesIO()
    images[0].save(
        buf,
        "PDF",
        save_all=True,
        append_images=images[1:],
        resolution=72.0,
        producer="image-studio",
    )
    return buf.getvalue()


def make_zip(files: list[tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for name, data in files:
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, data)
    return buf.getvalue()

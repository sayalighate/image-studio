"""Asset storage and resolution (uploads, data URIs, allowlisted URLs, LUTs)."""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageFilter

from app.core.config import Settings
from app.core.errors import NotFoundError, UnsupportedMediaError, ValidationFailed
from app.core.files import check_size, looks_like_svg, sniff_image
from app.core.security import Resolver, default_resolver, safe_fetch
from app.core.svg import sanitize_svg
from app.importers.cube import parse_cube
from app.renderer.html import ImageData
from app.storage.db import Store

_DATA_URI = re.compile(r"^data:([\w/+.-]+);base64,(.*)$", re.S)
_ASSET_ID = re.compile(r"^(?:asset:)?([0-9a-f]{24})$")
EXT = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/svg+xml": "svg"}


@lru_cache(maxsize=16)
def _lut_filter(path: str) -> ImageFilter.Color3DLUT:
    lut = parse_cube(Path(path).read_bytes())
    return ImageFilter.Color3DLUT(lut.size, lut.table, channels=3)


class Assets:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        resolver: Resolver = default_resolver,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.resolver = resolver
        self.transport = transport

    # ---------------------------------------------------------------- storing
    def _write(self, data: bytes, ext: str) -> str:
        digest = hashlib.sha256(data).hexdigest()[:24]
        self.settings.assets_dir.mkdir(parents=True, exist_ok=True)
        (self.settings.assets_dir / f"{digest}.{ext}").write_bytes(data)
        return digest

    def save_upload(self, data: bytes, filename: str) -> dict[str, Any]:
        check_size(data, self.settings.max_upload_bytes)
        name = Path(filename or "upload").name[:120]
        removed: list[str] = []
        if filename.lower().endswith(".cube"):
            lut = parse_cube(data)
            aid = self._write(data, "cube")
            row = {"id": aid, "kind": "lut", "filename": name, "mime": "text/x-cube",
                   "size": len(data), "width": lut.size, "height": lut.size}  # fmt: skip
            removed = lut.report.unsupported_items
        elif looks_like_svg(data):
            res = sanitize_svg(data)
            aid = self._write(res.svg, "svg")
            removed = res.removed
            row = {"id": aid, "kind": "svg", "filename": name, "mime": "image/svg+xml",
                   "size": len(res.svg), "width": None, "height": None}  # fmt: skip
        else:
            info = sniff_image(data, self.settings.max_image_px)
            aid = self._write(data, EXT[info.mime])
            row = {"id": aid, "kind": "image", "filename": name, "mime": info.mime,
                   "size": len(data), "width": info.width, "height": info.height}  # fmt: skip
        self.store.add_asset(row)
        return {**row, "sanitized_removed": removed}

    def path_for(self, asset: dict[str, Any]) -> Path:
        ext = "cube" if asset["kind"] == "lut" else EXT[asset["mime"]]
        return self.settings.assets_dir / f"{asset['id']}.{ext}"

    # ---------------------------------------------------------------- loading
    async def load(self, ref: str, field: str) -> ImageData:
        ref = ref.strip()
        if not ref:
            raise ValidationFailed("image source is empty", field)
        m = _ASSET_ID.match(ref)
        if m:
            asset = self.store.get_asset(m.group(1))
            if asset is None or asset["kind"] == "lut":
                raise NotFoundError(f"asset '{m.group(1)}' not found", field)
            return ImageData(self.path_for(asset).read_bytes(), asset["mime"])
        if ref.startswith("data:"):
            dm = _DATA_URI.match(ref)
            if not dm:
                raise ValidationFailed("malformed data URI", field)
            try:
                raw = base64.b64decode(dm.group(2), validate=False)
            except (binascii.Error, ValueError) as e:
                raise ValidationFailed("invalid base64 image", field) from e
            return self._checked(raw, field)
        if ref.startswith(("http://", "https://")):
            status, body, _ = await safe_fetch(
                ref,
                self.settings.hosts(self.settings.allowed_image_hosts),
                max_bytes=self.settings.max_upload_bytes,
                allow_private=self.settings.allow_private_network,
                resolver=self.resolver,
                transport=self.transport,
            )
            if status != 200:
                raise ValidationFailed(f"image URL returned HTTP {status}", field)
            return self._checked(body, field)
        raise ValidationFailed("image source must be an asset id, a data URI or an allowed https URL", field)

    def _checked(self, raw: bytes, field: str) -> ImageData:
        try:
            check_size(raw, self.settings.max_upload_bytes)
            if looks_like_svg(raw):
                return ImageData(sanitize_svg(raw).svg, "image/svg+xml")
            info = sniff_image(raw, self.settings.max_image_px)
        except UnsupportedMediaError as e:
            raise UnsupportedMediaError(e.message, field) from e
        return ImageData(raw, info.mime)

    def apply_lut(self, img: ImageData, lut_id: str, field: str) -> ImageData:
        asset = self.store.get_asset(lut_id.removeprefix("asset:"))
        if asset is None or asset["kind"] != "lut":
            raise NotFoundError(f"LUT '{lut_id}' not found", field)
        if img.mime == "image/svg+xml":
            raise ValidationFailed("LUTs cannot be applied to SVG images", field)
        flt = _lut_filter(str(self.path_for(asset)))
        with Image.open(io.BytesIO(img.data)) as src:
            src.load()
            alpha = src.getchannel("A") if "A" in src.getbands() else None
            out = src.convert("RGB").filter(flt)
            if alpha is not None:
                out.putalpha(alpha)
        buf = io.BytesIO()
        out.save(buf, "PNG")
        return ImageData(buf.getvalue(), "image/png")

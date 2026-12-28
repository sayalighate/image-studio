"""The one service layer. REST, MCP, CLI and automation all call this, never the renderer."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from app import RENDERER_VERSION
from app.automation.resize import parse_size, resize_preset
from app.core import variables as var
from app.core.assets import Assets
from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, ValidationFailed
from app.core.files import check_size
from app.core.models import (
    BackgroundLayer,
    CodeLayer,
    ImageLayer,
    Preset,
    preset_json_schema,
)
from app.importers.dispatch import import_binary
from app.importers.figma import import_figma
from app.renderer import code as codemod
from app.renderer import encode
from app.renderer.engine import Renderer
from app.renderer.fonts import FontRegistry
from app.renderer.html import Builder, HtmlDocument, ImageData
from app.storage.db import Store

log = logging.getLogger("studio.service")
MAX_DEFINITION_BYTES = 2 * 1024 * 1024


@dataclass
class RenderedImage:
    name: str
    png: bytes
    width: int
    height: int


@dataclass
class RenderResult:
    preset: str
    version: int
    format: str
    images: list[RenderedImage]
    data: bytes  # final payload in `format` (zip when several images and format is not pdf)
    mime: str
    filename: str
    warnings: list[dict[str, str | None]] = field(default_factory=list)
    render_ms: int = 0

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()

    def as_json(self) -> dict[str, Any]:
        return {
            "preset": self.preset,
            "version": self.version,
            "format": self.format,
            "mime": self.mime,
            "filename": self.filename,
            "count": len(self.images),
            "width": self.images[0].width,
            "height": self.images[0].height,
            "sha256": self.sha256,
            "bytes": len(self.data),
            "warnings": self.warnings,
            "data_base64": base64.b64encode(self.data).decode(),
        }

    def as_markdown(self) -> str:
        meta = f"{self.preset} v{self.version}, {self.images[0].width}x{self.images[0].height}"
        lines = [f"# {self.preset}", "", f"- size: {meta}", f"- sha256: `{self.sha256}`"]
        lines += [f"- warning ({w['code']}): {w['message']} [{w['field']}]" for w in self.warnings]
        if self.mime.startswith("image/"):
            b64 = base64.b64encode(self.data).decode()
            lines += ["", f"![{self.preset}](data:{self.mime};base64,{b64})"]
        else:
            lines += ["", f"_{self.mime} payload, {len(self.data)} bytes; use the image response._"]
        return "\n".join(lines) + "\n"


class Service:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        fonts: FontRegistry,
        assets: Assets,
        renderer: Renderer,
    ) -> None:
        self.settings = settings
        self.store = store
        self.fonts = fonts
        self.assets = assets
        self.renderer = renderer
        self._cache: OrderedDict[str, tuple[bytes, list[dict[str, Any]]]] = OrderedDict()

    # ================================================================ presets
    def list_presets(self) -> list[dict[str, Any]]:
        return self.store.list_presets()

    def get_definition(self, name: str, version: int | None = None) -> dict[str, Any]:
        d = self.store.get_preset(name, version)
        if d is None:
            what = f"preset '{name}'" + (f" version {version}" if version else "")
            raise NotFoundError(f"{what} not found", "name")
        return d

    def get_preset(self, name: str, version: int | None = None) -> Preset:
        return var.parse_preset(self.get_definition(name, version))

    def versions(self, name: str) -> list[int]:
        self.get_definition(name)
        return self.store.preset_versions(name)

    def create_preset(self, definition: dict[str, Any]) -> Preset:
        preset = var.parse_preset(definition)
        self.validate_static(preset)
        try:
            self.store.save_preset(preset.model_dump(mode="json", exclude_none=True), create=True)
        except KeyError as e:
            raise ConflictError(f"preset '{preset.name}' already exists", "name") from e
        return preset

    def update_preset(self, name: str, definition: dict[str, Any]) -> Preset:
        current = self.get_preset(name)
        definition = {**definition, "name": name}
        definition["version"] = current.version + 1  # server managed
        preset = var.parse_preset(definition)
        self.validate_static(preset)
        self._check_locks(current, preset)
        self.store.save_preset(preset.model_dump(mode="json", exclude_none=True), create=False)
        return preset

    def duplicate_preset(self, name: str, new_name: str) -> Preset:
        source = self.get_definition(name)
        return self.create_preset({**source, "name": new_name, "version": 1})

    def delete_preset(self, name: str) -> None:
        if not self.store.delete_preset(name):
            raise NotFoundError(f"preset '{name}' not found", "name")

    def schema(self, name: str | None = None) -> dict[str, Any]:
        """JSON Schema for the preset format, and for one preset's variables when `name` given."""
        if name is None:
            return preset_json_schema()
        p = self.get_preset(name)
        props: dict[str, Any] = {}
        types = {"string": "string", "number": "number", "bool": "boolean", "image": "string",
                 "color": "string"}  # fmt: skip
        for k, spec in p.variables.items():
            prop: dict[str, Any] = {"type": types[spec.type]}
            if spec.type == "image":
                prop["description"] = "asset id, data URI or allowed https URL"
            if spec.description:
                prop["description"] = spec.description
            if spec.default is not None:
                prop["default"] = spec.default
            if spec.enum:
                prop["enum"] = spec.enum
            if spec.type == "string":
                if spec.max is not None:
                    prop["maxLength"] = int(spec.max)
                if spec.min is not None:
                    prop["minLength"] = int(spec.min)
            elif spec.type == "number":
                if spec.max is not None:
                    prop["maximum"] = spec.max
                if spec.min is not None:
                    prop["minimum"] = spec.min
            props[k] = prop
        return {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "title": f"{p.name} variables",
            "type": "object",
            "properties": props,
            "required": [k for k, s in p.variables.items() if s.required and s.default is None],
            "additionalProperties": False,
        }

    def export_preset(self, name: str, fmt: str = "json", version: int | None = None) -> tuple[str, str]:
        d = self.get_definition(name, version)
        if fmt == "yaml":
            return yaml.safe_dump(d, sort_keys=True, allow_unicode=True), "application/yaml"
        return json.dumps(d, indent=2, sort_keys=True, ensure_ascii=False), "application/json"

    @staticmethod
    def parse_definition(data: bytes, filename: str = "") -> dict[str, Any]:
        if len(data) > MAX_DEFINITION_BYTES:
            raise ValidationFailed("preset definition is too large", "file")
        try:
            text = data.decode("utf-8-sig")
            obj = yaml.safe_load(text) if filename.lower().endswith((".yaml", ".yml")) else json.loads(text)
        except (UnicodeDecodeError, ValueError, yaml.YAMLError) as e:
            raise ValidationFailed(f"cannot parse preset: {e}", "file") from e
        if not isinstance(obj, dict):
            raise ValidationFailed("preset must be an object", "file")
        return obj

    def validate_static(self, preset: Preset) -> None:
        """Checks that need no variables: fonts exist, themes exist, safe zone sanity."""
        declared = set(preset.variables)
        for name in var.used_variables(preset):
            if name not in declared and not name.startswith("brand.") and name not in {"slide", "slides"}:
                raise ValidationFailed(f"template uses undeclared variable '{name}'", "layers")
            if name.startswith("brand.") and not self._brand_has(preset, name):
                raise ValidationFailed(f"template uses unknown brand value '{name}'", "brand")
        for i, layer in enumerate(preset.layers):
            f = getattr(layer, "font", None)
            if f and "{{" not in f:
                self.fonts.faces_for(f, f"layers[{i}].font")
            if isinstance(layer, CodeLayer) and "{{" not in layer.theme:
                codemod.theme_info(layer.theme)
        carousels = [i for i, la in enumerate(preset.layers) if isinstance(la, CodeLayer) and la.carousel]
        if len(carousels) > 1:
            raise ValidationFailed("only one code layer can use carousel", f"layers[{carousels[1]}]")

    @staticmethod
    def _brand_has(preset: Preset, name: str) -> bool:
        if not preset.brand:
            return False
        _, kind, key = name.split(".", 2) if name.count(".") >= 2 else (name, "", "")
        if name == "brand.logo":
            return bool(preset.brand.logo)
        return key in (preset.brand.colors if kind == "colors" else preset.brand.fonts)

    @staticmethod
    def _check_locks(old: Preset, new: Preset) -> None:
        new_by_id = {la.id: la for la in new.layers if la.id}
        for la in old.layers:
            if not la.locked:
                continue
            other = new_by_id.get(la.id or "")
            if other is None or other.model_dump() != la.model_dump():
                raise ConflictError(
                    f"layer '{la.id}' is locked; unlock it before changing or removing it",
                    f"layers.{la.id}",
                    code="layer_locked",
                )

    # ================================================================ rendering
    async def render_preset_name(self, name: str, variables: dict[str, Any] | None = None, **kw: Any) -> RenderResult:
        version = kw.pop("version", None)
        return await self.render(self.get_preset(name, version), variables, **kw)

    async def render(
        self,
        preset: Preset,
        variables: dict[str, Any] | None = None,
        *,
        fmt: str = "png",
        quality: int = 90,
        size: str | None = None,
        guides: bool = False,
    ) -> RenderResult:
        t0 = time.perf_counter()
        fmt = encode.normalize_format(fmt)
        if not 1 <= quality <= 100:
            raise ValidationFailed("quality must be 1-100", "quality")
        if size:
            w, h = parse_size(size)
            preset = resize_preset(preset, w, h)
        values = var.resolve_variables(preset, variables)
        probe = var.resolve_layers(preset, values, {"slide": 1, "slides": 1})
        slices = self._carousel_slices(preset, probe)
        image_cache: dict[str, ImageData] = {}
        pngs: list[RenderedImage] = []
        warnings: list[dict[str, str | None]] = []
        total = len(slices)
        for n, code_slice in enumerate(slices, start=1):
            layers = var.resolve_layers(preset, values, {"slide": n, "slides": total})
            images = await self._load_images(layers, image_cache)
            doc = Builder(preset, self.fonts, images).build(layers, code_slice=code_slice, guides=guides)
            doc_warnings = doc.warnings
            png = await self._render_doc(doc, layers)
            pngs.append(RenderedImage(f"{preset.name}-{n:02d}.png", png, doc.width, doc.height))
            for w_ in doc_warnings:
                if w_ not in warnings:
                    warnings.append(w_)
        data, mime, filename = self._package(preset.name, pngs, fmt, quality)
        ms = int((time.perf_counter() - t0) * 1000)
        log.info(
            "render",
            extra={"preset": preset.name, "version": preset.version, "ms": ms, "images": total},
        )
        return RenderResult(preset.name, preset.version, fmt, pngs, data, mime, filename, warnings, ms)

    def _package(self, name: str, imgs: list[RenderedImage], fmt: str, quality: int) -> tuple[bytes, str, str]:
        ext = encode.EXT[fmt]
        if fmt == "pdf":
            return encode.encode_pdf([i.png for i in imgs]), "application/pdf", f"{name}.pdf"
        if fmt == "zip":
            files = [(i.name, i.png) for i in imgs]
            return encode.make_zip(files), "application/zip", f"{name}.zip"
        if len(imgs) == 1:
            return (
                encode.encode_one(imgs[0].png, fmt, quality),
                encode.FORMATS[fmt],
                f"{name}.{ext}",
            )
        files = [(i.name.rsplit(".", 1)[0] + f".{ext}", encode.encode_one(i.png, fmt, quality)) for i in imgs]
        return encode.make_zip(files), "application/zip", f"{name}.zip"

    def _carousel_slices(self, preset: Preset, layers: list[Any]) -> list[tuple[int, int] | None]:
        for i, layer in enumerate(layers):
            if isinstance(layer, CodeLayer) and layer.carousel and layer.visible:
                lines = codemod.build_lines(layer, f"layers[{i}]")
                header = 56 if layer.frame != "none" else 0
                cap = codemod.capacity(layer.box[3], header, layer.padding, layer.font_size, layer.line_height)
                if len(lines) <= cap:
                    return [None]
                n = -(-len(lines) // cap)
                if n > 20:
                    raise ValidationFailed(f"carousel would need {n} slides (max 20)", f"layers[{i}]")
                return [(k * cap, min(len(lines), (k + 1) * cap)) for k in range(n)]
        return [None]

    async def _load_images(self, layers: list[Any], cache: dict[str, ImageData]) -> dict[int, ImageData]:
        out: dict[int, ImageData] = {}
        for i, layer in enumerate(layers):
            if not layer.visible:
                continue
            ref: str | None = None
            if isinstance(layer, ImageLayer):
                ref = layer.src
                if not ref.strip():
                    raise ValidationFailed("image source is empty", f"layers[{i}].src")
            elif isinstance(layer, BackgroundLayer) and layer.src:
                ref = layer.src
            if not ref:
                continue
            f = f"layers[{i}].src"
            key = ref + "|" + (getattr(layer, "lut", None) or "")
            if key not in cache:
                img = await self.assets.load(ref, f)
                lut = getattr(layer, "lut", None)
                if lut:
                    img = self.assets.apply_lut(img, lut, f"layers[{i}].lut")
                cache[key] = img
            out[i] = cache[key]
        return out

    async def _render_doc(self, doc: HtmlDocument, layers: list[Any]) -> bytes:
        key = hashlib.sha256(
            f"{RENDERER_VERSION}|{self.renderer.chromium_version}|{doc.content_hash()}".encode()
        ).hexdigest()
        hit = self._cache.get(key)
        if hit is None:
            out = await self.renderer.render(doc)
            self._raise_on_overflow(out.checks, doc, layers)
            self._cache[key] = (out.png, out.checks)
            while len(self._cache) > 32:
                self._cache.popitem(last=False)
            return out.png
        self._cache.move_to_end(key)
        return hit[0]

    @staticmethod
    def _raise_on_overflow(checks: list[dict[str, Any]], doc: HtmlDocument, layers: list[Any]) -> None:
        for c in checks:
            if c["fits"]:
                continue
            idx = int(c["idx"])
            layer = layers[idx]
            if c["kind"] == "text":
                lo = layer.size if isinstance(layer.size, int) else layer.size[0]
                raise ValidationFailed(
                    f"text does not fit its box even at the minimum size of {lo}px. "
                    "Shorten the text, enlarge the box or lower size[0].",
                    f"layers[{idx}].value",
                    code="text_overflow",
                )
            if c["kind"] == "code":
                hint = "" if layer.carousel else " Set carousel: true to split it across images."
                raise ValidationFailed(
                    "code does not fit its box. Reduce font_size, enlarge the box or shorten long lines." + hint,
                    f"layers[{idx}].value",
                    code="code_overflow",
                )
            raise ValidationFailed(
                "table does not fit its box. Reduce font_size or rows.",
                f"layers[{idx}].rows",
                code="table_overflow",
            )

    # ================================================================ files
    def save_asset(self, data: bytes, filename: str) -> dict[str, Any]:
        return self.assets.save_upload(data, filename)

    def save_font(self, data: bytes, filename: str) -> dict[str, Any]:
        face = self.fonts.add_upload(data, filename, self.settings.max_upload_bytes)
        return {"id": face.id, "family": face.family, "weights": [face.wmin, face.wmax],
                "italic": face.italic, "format": face.ext}  # fmt: skip

    def list_fonts(self) -> list[dict[str, Any]]:
        return [
            {"id": f.id, "family": f.family, "weights": [f.wmin, f.wmax], "italic": f.italic,
             "format": f.ext, "bundled": f.bundled}
            for f in self.fonts.faces()
        ]  # fmt: skip

    # ================================================================ import
    def import_file(
        self,
        data: bytes,
        filename: str,
        *,
        name: str | None = None,
        save: bool = True,
        replace: bool = False,
    ) -> dict[str, Any]:
        check_size(data, self.settings.max_upload_bytes)
        ext = Path(filename).suffix.lower()
        if ext in {".json", ".yaml", ".yml"}:
            definition = self.parse_definition(data, filename)
            if name:
                definition["name"] = name
            report: dict[str, Any] = {
                "converted": len(definition.get("layers", [])),
                "unsupported": [],
            }
        else:
            res = import_binary(
                data, filename, name, lambda d, fn: self.assets.save_upload(d, fn)["id"],
                set(self.fonts.families()),
            )  # fmt: skip
            definition, report = res.preset, res.report.to_dict()
        return self._finish_import(definition, report, save, replace)

    async def import_figma(
        self, file_key: str, node_id: str, *, name: str | None = None, save: bool = True,
        replace: bool = False,
    ) -> dict[str, Any]:  # fmt: skip
        res = await import_figma(
            self.settings, file_key, node_id, name, set(self.fonts.families()),
            resolver=self.assets.resolver, transport=self.assets.transport,
        )  # fmt: skip
        return self._finish_import(res.preset, res.report.to_dict(), save, replace)

    def _finish_import(
        self, definition: dict[str, Any], report: dict[str, Any], save: bool, replace: bool
    ) -> dict[str, Any]:
        preset = var.parse_preset(definition)
        self.validate_static(preset)
        if save:
            exists = self.store.get_preset(preset.name) is not None
            if exists and not replace:
                raise ConflictError(
                    f"preset '{preset.name}' already exists (pass replace=true to add a version)",
                    "name",
                )
            preset = self.update_preset(preset.name, definition) if exists else self.create_preset(definition)
        return {
            "preset": preset.model_dump(mode="json", exclude_none=True),
            "report": report,
            "saved": save,
        }

    # ================================================================ seeding
    def seed_presets(self, directory: Path) -> int:
        n = 0
        if not directory.is_dir():
            return 0
        for p in sorted(directory.glob("*.json")) + sorted(directory.glob("*.y*ml")):
            d = self.parse_definition(p.read_bytes(), p.name)
            if self.store.get_preset(str(d.get("name"))) is None:
                self.create_preset(d)
                n += 1
        return n

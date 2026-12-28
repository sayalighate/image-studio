"""REST routes. Every handler delegates to the shared service layer."""

from __future__ import annotations

import asyncio
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from app import __version__
from app.automation.batch import BatchSpec
from app.automation.scheduler import parse_cron
from app.core.container import Container
from app.core.errors import NotFoundError, PayloadTooLargeError
from app.core.models import Preset
from app.core.security import extract_key
from app.core.service import RenderResult

public = APIRouter()


def box_of(request: Request) -> Container:
    box: Container = request.app.state.box
    return box


def auth(request: Request) -> str:
    box = box_of(request)
    key_id = box.keys.verify(extract_key(dict(request.scope["headers"])))
    box.limiter.check(key_id)
    return key_id


v1 = APIRouter(dependencies=[Depends(auth)])
Box = Annotated[Container, Depends(box_of)]


@public.get("/health")
async def health(request: Request) -> dict[str, Any]:
    box = box_of(request)
    browser_ok = bool(box.renderer._browser and box.renderer._browser.is_connected())
    return {"status": "ok" if browser_ok else "degraded", "version": __version__,
            "chromium": browser_ok}  # fmt: skip


# --------------------------------------------------------------------------- bodies
class RenderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    variables: dict[str, Any] = Field(default_factory=dict)
    format: str = "png"
    quality: int = 90
    size: str | None = None
    version: int | None = None
    response: Literal["image", "json", "markdown"] | None = None


class PreviewBody(RenderBody):
    preset: dict[str, Any]
    guides: bool = True


class FigmaBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file_key: str
    node_id: str
    name: str | None = None
    save: bool = True
    replace: bool = False


class DuplicateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str


class ScheduleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cron: str
    batch: BatchSpec


def respond(request: Request, res: RenderResult, mode: str | None) -> Response:
    if mode is None:
        accept = request.headers.get("accept", "")
        mode = "json" if "application/json" in accept else ("markdown" if "text/markdown" in accept else "image")
    if mode == "json":
        return JSONResponse(res.as_json())
    if mode == "markdown":
        return PlainTextResponse(res.as_markdown(), media_type="text/markdown; charset=utf-8")
    return Response(
        res.data,
        media_type=res.mime,
        headers={
            "Content-Disposition": f'inline; filename="{res.filename}"',
            "X-Preset-Version": str(res.version),
            "X-Content-SHA256": res.sha256,
            "X-Render-Warnings": str(len(res.warnings)),
        },
    )


async def read_upload(box: Container, file: UploadFile) -> bytes:
    limit = box.settings.max_upload_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise PayloadTooLargeError(f"file exceeds the {limit // (1024 * 1024)} MB limit", "file")
    return data


# --------------------------------------------------------------------------- presets
@v1.get("/presets")
async def list_presets(box: Box) -> list[dict[str, Any]]:
    return box.service.list_presets()


@v1.post("/presets", status_code=201)
async def create_preset(definition: dict[str, Any], box: Box) -> dict[str, Any]:
    p = box.service.create_preset(definition)
    return p.model_dump(mode="json", exclude_none=True)


@v1.post("/presets/import")
async def import_preset(
    box: Box,
    file: Annotated[UploadFile, File()],
    name: Annotated[str | None, Form()] = None,
    save: Annotated[bool, Form()] = True,
    replace: Annotated[bool, Form()] = False,
) -> dict[str, Any]:
    data = await read_upload(box, file)
    return await asyncio.to_thread(
        box.service.import_file,
        data,
        file.filename or "upload",
        name=name,
        save=save,
        replace=replace,
    )


@v1.post("/presets/import/figma")
async def import_figma(body: FigmaBody, box: Box) -> dict[str, Any]:
    return await box.service.import_figma(
        body.file_key, body.node_id, name=body.name, save=body.save, replace=body.replace
    )


@v1.get("/presets/{name}")
async def get_preset(name: str, box: Box, version: Annotated[int | None, Query(ge=1)] = None) -> dict[str, Any]:
    return box.service.get_definition(name, version)


@v1.put("/presets/{name}")
async def update_preset(name: str, definition: dict[str, Any], box: Box) -> dict[str, Any]:
    return box.service.update_preset(name, definition).model_dump(mode="json", exclude_none=True)


@v1.delete("/presets/{name}", status_code=204)
async def delete_preset(name: str, box: Box) -> Response:
    box.service.delete_preset(name)
    return Response(status_code=204)


@v1.post("/presets/{name}/duplicate", status_code=201)
async def duplicate_preset(name: str, body: DuplicateBody, box: Box) -> dict[str, Any]:
    return box.service.duplicate_preset(name, body.name).model_dump(mode="json", exclude_none=True)


@v1.get("/presets/{name}/export")
async def export_preset(
    name: str,
    box: Box,
    format: Annotated[Literal["json", "yaml"], Query()] = "json",
    version: Annotated[int | None, Query(ge=1)] = None,
) -> Response:
    text, mime = box.service.export_preset(name, format, version)
    return Response(
        text, media_type=mime,
        headers={"Content-Disposition": f'attachment; filename="{name}.{format}"'},
    )  # fmt: skip


@v1.get("/presets/{name}/versions")
async def preset_versions(name: str, box: Box) -> dict[str, Any]:
    return {"name": name, "versions": box.service.versions(name)}


@v1.get("/presets/{name}/schema")
async def preset_schema(name: str, box: Box) -> dict[str, Any]:
    return box.service.schema(name)


@v1.get("/schema")
async def preset_format_schema(box: Box) -> dict[str, Any]:
    return box.service.schema(None)


# --------------------------------------------------------------------------- render
@v1.post("/preview")
async def preview(body: PreviewBody, request: Request, box: Box) -> Response:
    from app.core.variables import parse_preset

    preset: Preset = parse_preset(body.preset)
    box.service.validate_static(preset)
    res = await box.service.render(
        preset, body.variables, fmt=body.format, quality=body.quality, size=body.size,
        guides=body.guides,
    )  # fmt: skip
    return respond(request, res, body.response)


@v1.post("/render/{name}")
async def render(name: str, body: RenderBody, request: Request, box: Box) -> Response:
    res = await box.service.render_preset_name(
        name, body.variables, fmt=body.format, quality=body.quality, size=body.size,
        version=body.version,
    )  # fmt: skip
    return respond(request, res, body.response)


# --------------------------------------------------------------------------- batch, jobs, schedules
@v1.post("/batch", status_code=202)
async def batch(spec: BatchSpec, box: Box) -> dict[str, str]:
    return {"job_id": box.jobs.submit(spec)}


@v1.get("/jobs/{job_id}")
async def get_job(job_id: str, box: Box) -> dict[str, Any]:
    return box.jobs.get(job_id)


@v1.get("/jobs/{job_id}/result")
async def job_result(job_id: str, box: Box) -> FileResponse:
    path = box.jobs.result_path(job_id)
    if not path.exists():
        raise NotFoundError("job result is no longer available", "id")
    return FileResponse(path, media_type="application/zip", filename=f"{job_id}.zip")


@v1.post("/schedules", status_code=201)
async def create_schedule(body: ScheduleBody, box: Box) -> dict[str, Any]:
    parse_cron(body.cron)
    box.jobs.validate(body.batch)
    sid = uuid.uuid4().hex[:12]
    box.store.add_schedule(sid, body.batch.model_dump(mode="json"), body.cron)
    return {"id": sid, "cron": body.cron}


@v1.get("/schedules")
async def list_schedules(box: Box) -> list[dict[str, Any]]:
    return box.store.list_schedules()


@v1.delete("/schedules/{sid}", status_code=204)
async def delete_schedule(sid: str, box: Box) -> Response:
    if not box.store.delete_schedule(sid):
        raise NotFoundError(f"schedule '{sid}' not found", "id")
    return Response(status_code=204)


# --------------------------------------------------------------------------- assets, fonts
@v1.post("/assets", status_code=201)
async def upload_asset(box: Box, file: Annotated[UploadFile, File()]) -> dict[str, Any]:
    data = await read_upload(box, file)
    return await asyncio.to_thread(box.service.save_asset, data, file.filename or "upload")


@v1.get("/assets")
async def list_assets(box: Box) -> list[dict[str, Any]]:
    return box.store.list_assets()


@v1.get("/assets/{asset_id}")
async def get_asset(asset_id: str, box: Box) -> FileResponse:
    asset = box.store.get_asset(asset_id)
    if asset is None:
        raise NotFoundError(f"asset '{asset_id}' not found", "id")
    return FileResponse(
        box.assets.path_for(asset), media_type=asset["mime"],
        headers={"Content-Security-Policy": "sandbox; default-src 'none'"},
    )  # fmt: skip


@v1.post("/fonts", status_code=201)
async def upload_font(box: Box, file: Annotated[UploadFile, File()]) -> dict[str, Any]:
    data = await read_upload(box, file)
    return await asyncio.to_thread(box.service.save_font, data, file.filename or "font")


@v1.get("/fonts")
async def list_fonts(box: Box) -> list[dict[str, Any]]:
    return box.service.list_fonts()

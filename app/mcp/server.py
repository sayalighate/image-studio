"""MCP server (official SDK): stdio and authenticated Streamable HTTP over the shared service."""

from __future__ import annotations

import base64
import json
import re
from typing import Any

from mcp.server.fastmcp import FastMCP, Image
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.container import Container
from app.core.errors import StudioError
from app.core.security import extract_key


def _fail(e: StudioError) -> ValueError:
    return ValueError(json.dumps(e.to_dict()))


_ASSET = re.compile(r"^[0-9a-f]{24}$")


def image_ref(image: str) -> str:
    if image.startswith(("data:", "asset:", "http")) or _ASSET.match(image):
        return image
    return f"data:image/png;base64,{image}"  # raw base64; the real type is sniffed


class McpAuth:
    """ASGI wrapper: API key + rate limit before any MCP traffic reaches the SDK."""

    def __init__(self, app: ASGIApp, box: Container) -> None:
        self.app, self.box = app, box

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        try:
            key_id = self.box.keys.verify(extract_key(dict(scope["headers"])))
            self.box.limiter.check(key_id)
        except StudioError as e:
            headers = {"WWW-Authenticate": 'Bearer realm="image-studio"'} if e.status == 401 else {}
            if hasattr(e, "retry_after"):
                headers["Retry-After"] = str(e.retry_after)
            await JSONResponse(e.to_dict(), e.status, headers)(scope, receive, send)
            return
        await self.app(scope, receive, send)


def wrap_auth(app: ASGIApp, box: Container) -> ASGIApp:
    return McpAuth(app, box)


def build_mcp(box: Container) -> FastMCP:
    s = box.settings
    hosts = [h.strip() for h in s.mcp_allowed_hosts.split(",") if h.strip()]
    mcp = FastMCP(
        "image-studio",
        instructions="Render social images from presets. Call list_presets, then get_preset_schema, then render_image.",
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=hosts,
            allowed_origins=[f"http://{h}" for h in hosts] + [f"https://{h}" for h in hosts],
        ),
    )
    svc = box.service

    @mcp.tool()
    def list_presets() -> list[dict[str, Any]]:
        """List available presets (name, version, description)."""
        return svc.list_presets()

    @mcp.tool()
    def get_preset_schema(name: str) -> dict[str, Any]:
        """JSON Schema of the variables a preset accepts, plus its canvas size."""
        try:
            preset = svc.get_preset(name)
            return {
                "name": preset.name,
                "version": preset.version,
                "description": preset.description,
                "canvas": [preset.canvas.width, preset.canvas.height],
                "variables_schema": svc.schema(name),
            }
        except StudioError as e:
            raise _fail(e) from e

    @mcp.tool()
    def create_preset(definition: dict[str, Any]) -> dict[str, Any]:
        """Create a preset from a definition (see the preset JSON Schema)."""
        try:
            p = svc.create_preset(definition)
        except StudioError as e:
            raise _fail(e) from e
        return {"name": p.name, "version": p.version}

    @mcp.tool()
    async def render_image(
        name: str,
        variables: dict[str, Any] | None = None,
        image: str | None = None,
        format: str = "png",
    ) -> Any:
        """Render a preset. `image` (base64, data URI or asset id) fills the preset's image variable."""
        try:
            values = dict(variables or {})
            if image:
                preset = svc.get_preset(name)
                target = (
                    "image"
                    if "image" in preset.variables
                    else next((k for k, v in preset.variables.items() if v.type == "image"), "")
                )
                if not target:
                    raise ValueError(
                        json.dumps({"code": "validation_error", "field": "image",
                                    "message": "this preset has no image variable"})
                    )  # fmt: skip
                values[target] = image_ref(image)
            res = await svc.render_preset_name(name, values, fmt=format)
        except StudioError as e:
            raise _fail(e) from e
        if res.mime.startswith("image/"):
            return Image(data=res.data, format=res.mime.split("/")[1])
        return json.dumps({"mime": res.mime, "filename": res.filename, "sha256": res.sha256,
                           "data_base64": base64.b64encode(res.data).decode()})  # fmt: skip

    return mcp

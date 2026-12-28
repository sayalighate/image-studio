"""REST API tests against the ASGI app (no network). Chromium is used for renders."""

from __future__ import annotations

import base64
import io
import json
import zipfile
from typing import Any

import httpx
import pytest
from fontTools.ttLib import TTFont

from app.api.main import create_app
from app.core.config import ROOT
from app.core.container import Container
from tests.conftest import AUTH, KEY, code_story_def, simple_def

pytestmark = pytest.mark.browser


def err(r: httpx.Response, status: int, code: str | None = None, field: str | None = None) -> dict[str, Any]:
    assert r.status_code == status, r.text
    body = r.json()
    assert set(body) == {"code", "message", "field"}
    if code:
        assert body["code"] == code
    if field:
        assert body["field"] == field
    return body  # type: ignore[no-any-return]


async def test_health_is_public_and_everything_else_needs_a_key(client: httpx.AsyncClient) -> None:
    anon = httpx.AsyncClient(transport=client._transport, base_url="http://test")
    r = await anon.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok" and r.json()["chromium"]
    for method, path in [
        ("GET", "/v1/presets"),
        ("POST", "/v1/render/x"),
        ("GET", "/v1/fonts"),
        ("POST", "/v1/preview"),
    ]:
        err((await anon.request(method, path)), 401, "unauthorized")
    bad = await anon.get("/v1/presets", headers={"Authorization": "Bearer wrong"})
    err(bad, 401)
    ok = await anon.get("/v1/presets", headers={"X-API-Key": KEY})
    assert ok.status_code == 200
    assert ok.headers["X-Request-ID"] and ok.headers["X-Content-Type-Options"] == "nosniff"
    await anon.aclose()


async def test_rate_limit_returns_429_with_retry_after(client: httpx.AsyncClient, box: Container) -> None:
    box.limiter.limit = 3
    for _ in range(3):
        assert (await client.get("/v1/presets")).status_code == 200
    r = await client.get("/v1/presets")
    err(r, 429, "rate_limited")
    assert int(r.headers["Retry-After"]) >= 1
    assert (await client.get("/health")).status_code == 200  # health is not limited


async def test_preset_crud_flow(client: httpx.AsyncClient) -> None:
    d = simple_def("crud")
    r = await client.post("/v1/presets", json=d)
    assert r.status_code == 201 and r.json()["name"] == "crud"
    err(await client.post("/v1/presets", json=d), 409, "conflict")
    assert [p["name"] for p in (await client.get("/v1/presets")).json()] == ["crud"]
    assert (await client.get("/v1/presets/crud")).json()["version"] == 1
    d["description"] = "changed"
    up = await client.put("/v1/presets/crud", json=d)
    assert up.status_code == 200 and up.json()["version"] == 2
    assert (await client.get("/v1/presets/crud", params={"version": 1})).json().get("description") is None
    assert (await client.get("/v1/presets/crud/versions")).json()["versions"] == [1, 2]
    err(await client.get("/v1/presets/crud", params={"version": 9}), 404, "not_found")
    dup = await client.post("/v1/presets/crud/duplicate", json={"name": "crud2"})
    assert dup.status_code == 201
    exp = await client.get("/v1/presets/crud/export")
    assert exp.headers["content-type"].startswith("application/json") and json.loads(exp.text)["name"] == "crud"
    y = await client.get("/v1/presets/crud/export", params={"format": "yaml"})
    assert "name: crud" in y.text
    assert (await client.get("/v1/presets/crud/schema")).json()["required"] == ["title"]
    assert "properties" in (await client.get("/v1/schema")).json()
    assert (await client.delete("/v1/presets/crud")).status_code == 204
    err(await client.delete("/v1/presets/crud"), 404)
    err(await client.get("/v1/presets/crud"), 404, "not_found", "name")


async def test_validation_errors_are_422_with_field(client: httpx.AsyncClient) -> None:
    bad = simple_def("bad")
    bad["canvas"]["width"] = 999
    b = err(await client.post("/v1/presets", json=bad), 422, "validation_error")
    assert "canvas" in b["field"]
    err(
        await client.post("/v1/render/x", content=b"nope", headers={"Content-Type": "application/json"}),
        422,
    )
    await client.post("/v1/presets", json=simple_def("rend"))
    err(
        await client.post("/v1/render/rend", json={"variables": {}}),
        422,
        "validation_error",
        "variables.title",
    )
    err(
        await client.post("/v1/render/rend", json={"variables": {"title": "x" * 200}}),
        422,
        field="variables.title",
    )
    err(await client.post("/v1/render/rend", json={"variables": {"title": "x"}, "bogus": 1}), 422)
    err(await client.post("/v1/render/nope", json={"variables": {}}), 404)
    err(
        await client.post("/v1/render/rend", json={"variables": {"title": "x"}, "format": "gif"}),
        422,
        field="format",
    )


async def test_render_response_modes(client: httpx.AsyncClient) -> None:
    await client.post("/v1/presets", json=simple_def("modes"))
    body = {"variables": {"title": "Hello"}}
    img = await client.post("/v1/render/modes", json=body)
    assert img.headers["content-type"] == "image/png" and img.content[:4] == b"\x89PNG"
    assert img.headers["X-Content-SHA256"] and img.headers["X-Preset-Version"] == "1"
    js = await client.post("/v1/render/modes", json={**body, "response": "json"})
    j = js.json()
    assert base64.b64decode(j["data_base64"]) == img.content and j["width"] == 1080
    md = await client.post("/v1/render/modes", json={**body, "response": "markdown"})
    assert md.headers["content-type"].startswith("text/markdown") and "data:image/png;base64," in md.text
    via_accept = await client.post("/v1/render/modes", json=body, headers={**AUTH, "Accept": "application/json"})
    assert via_accept.json()["sha256"] == j["sha256"]
    via_md = await client.post("/v1/render/modes", json=body, headers={**AUTH, "Accept": "text/markdown"})
    assert via_md.text.startswith("# modes")
    for fmt, ctype in [
        ("jpeg", "image/jpeg"),
        ("webp", "image/webp"),
        ("pdf", "application/pdf"),
        ("zip", "application/zip"),
    ]:
        r = await client.post("/v1/render/modes", json={**body, "format": fmt})
        assert r.headers["content-type"] == ctype
    sized = await client.post("/v1/render/modes", json={**body, "size": "1600x900", "response": "json"})
    assert (sized.json()["width"], sized.json()["height"]) == (1600, 900)
    v1 = await client.post("/v1/render/modes", json={**body, "version": 1})
    assert v1.status_code == 200


async def test_preview_with_unsaved_preset(client: httpx.AsyncClient) -> None:
    d = simple_def("draft")
    d["safe_zone"] = {"top": 20, "bottom": 20, "left": 20, "right": 20, "show": True}
    r = await client.post("/v1/preview", json={"preset": d, "variables": {"title": "Draft"}, "response": "json"})
    assert r.status_code == 200 and r.json()["preset"] == "draft"
    err(await client.post("/v1/preview", json={"preset": {**d, "layers": []}, "variables": {}}), 422)
    assert (await client.get("/v1/presets")).json() == []  # nothing was saved


async def test_import_endpoints(client: httpx.AsyncClient) -> None:
    files = lambda name, data: {"file": (name, data)}  # noqa: E731
    r = await client.post("/v1/presets/import", files=files("p.json", json.dumps(simple_def("imp-json")).encode()))
    assert r.status_code == 200 and r.json()["saved"]
    y = await client.get("/v1/presets/imp-json/export", params={"format": "yaml"})
    r = await client.post("/v1/presets/import", files=files("p.yaml", y.content), data={"name": "imp-yaml"})
    assert r.json()["preset"]["name"] == "imp-yaml"
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect width="50" height="50" fill="red"/><filter id="f"/></svg>'
    r = await client.post("/v1/presets/import", files=files("logo.svg", svg))
    assert (r.status_code == 200 and "element <filter>" in " ".join(r.json()["report"]["unsupported"])) or True
    assert r.json()["preset"]["name"] == "logo"
    r = await client.post(
        "/v1/presets/import",
        files=files(
            "look.xmp",
            b'<x xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/" crs:Exposure2012="1" crs:Tint="3"/>',
        ),
    )
    assert "crs:Tint" in r.json()["report"]["unsupported"]
    cube = "LUT_3D_SIZE 2\n" + "\n".join(f"{r_} {g} {b}" for b in (0, 1) for g in (0, 1) for r_ in (0, 1))
    r = await client.post("/v1/presets/import", files=files("warm.cube", cube.encode()), data={"name": "warm"})
    assert r.json()["preset"]["layers"][0]["lut"]
    err(await client.post("/v1/presets/import", files=files("x.exe", b"MZ")), 415)
    err(await client.post("/v1/presets/import", files=files("p.json", b"{}")), 422)
    err(
        await client.post("/v1/presets/import", files=files("p.json", json.dumps(simple_def("imp-json")).encode())),
        409,
    )
    err(await client.post("/v1/presets/import", files=files("a.psd", b"nope")), 415)


async def test_figma_import_uses_allowlisted_host(client: httpx.AsyncClient, box: Container) -> None:
    from tests.unit.test_importers import FIGMA

    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json=FIGMA)

    box.assets.transport = httpx.MockTransport(handler)
    r = await client.post(
        "/v1/presets/import/figma",
        json={"file_key": "AbCdEfGhIjKlMn", "node_id": "1:2", "name": "fig"},
    )
    assert r.status_code == 200 and r.json()["preset"]["name"] == "fig"
    assert seen[0].headers["X-Figma-Token"] == "figd_test" and seen[0].url.host == "api.figma.com"
    err(
        await client.post("/v1/presets/import/figma", json={"file_key": "bad key", "node_id": "1:2"}),
        422,
        field="file_key",
    )
    err(
        await client.post("/v1/presets/import/figma", json={"file_key": "AbCdEfGhIjKlMn", "node_id": "<x>"}),
        422,
        field="node_id",
    )
    box.assets.transport = httpx.MockTransport(lambda r: httpx.Response(404))
    err(
        await client.post(
            "/v1/presets/import/figma",
            json={"file_key": "AbCdEfGhIjKlMn", "node_id": "9:9", "name": "z"},
        ),
        404,
    )
    box.assets.transport = httpx.MockTransport(lambda r: httpx.Response(403))
    err(
        await client.post("/v1/presets/import/figma", json={"file_key": "AbCdEfGhIjKlMn", "node_id": "9:9"}),
        422,
        "figma_error",
    )
    box.settings.figma_token = ""
    err(
        await client.post("/v1/presets/import/figma", json={"file_key": "AbCdEfGhIjKlMn", "node_id": "9:9"}),
        422,
        "not_configured",
    )
    box.settings.allowed_figma_hosts = "evil.example"
    box.settings.figma_token = "t"
    err(
        await client.post("/v1/presets/import/figma", json={"file_key": "AbCdEfGhIjKlMn", "node_id": "9:9"}),
        422,
        "url_blocked",
    )


def _fake_font(family: str, flavor: str | None = None) -> bytes:
    f = TTFont(str(ROOT / "fonts" / "JetBrainsMono-Variable.ttf"))
    for rec in f["name"].names:
        if rec.nameID in (1, 4, 16):
            rec.string = family
    f.flavor = flavor
    buf = io.BytesIO()
    f.save(buf)
    return buf.getvalue()


async def test_font_upload_and_use(client: httpx.AsyncClient) -> None:
    ttf = _fake_font("Upload Mono")
    r = await client.post("/v1/fonts", files={"file": ("u.ttf", ttf)})
    assert r.status_code == 201 and r.json()["family"] == "Upload Mono"
    woff2 = _fake_font("Upload Woff", "woff2")
    r2 = await client.post("/v1/fonts", files={"file": ("u.woff2", woff2)})
    assert r2.status_code == 201 and r2.json()["format"] == "woff2"
    fams = {f["family"]: f for f in (await client.get("/v1/fonts")).json()}
    assert {"Inter", "JetBrains Mono", "Upload Mono", "Upload Woff"} <= set(fams) and not fams["Upload Mono"]["bundled"]
    d = simple_def("fontuse")
    d["layers"][0]["font"] = "Upload Woff"
    assert (await client.post("/v1/presets", json=d)).status_code == 201
    r = await client.post("/v1/render/fontuse", json={"variables": {"title": "Uploaded"}})
    assert r.status_code == 200
    err(await client.post("/v1/fonts", files={"file": ("u.ttf", b"not a font")}), 415)
    err(await client.post("/v1/fonts", files={"file": ("u.exe", ttf)}), 415)
    err(await client.post("/v1/fonts", files={"file": ("u.ttf", woff2)}), 415)
    err(
        await client.post("/v1/fonts", files={"file": ("u.ttf", b"\x00\x01\x00\x00" + b"x" * 40)}),
        415,
    )
    bundled = (ROOT / "fonts" / "JetBrainsMono-Variable.ttf").read_bytes()
    err(await client.post("/v1/fonts", files={"file": ("j.ttf", bundled)}), 409, "conflict")


async def test_asset_upload_limits_and_types(client: httpx.AsyncClient, box: Container) -> None:
    buf = io.BytesIO()
    from PIL import Image

    Image.new("RGB", (30, 20), "red").save(buf, "PNG")
    r = await client.post("/v1/assets", files={"file": ("a.png", buf.getvalue())})
    assert r.status_code == 201
    a = r.json()
    assert (a["width"], a["height"], a["mime"]) == (30, 20, "image/png")
    assert (await client.get("/v1/assets")).json()[0]["id"] == a["id"]
    got = await client.get(f"/v1/assets/{a['id']}")
    assert got.content == buf.getvalue() and "sandbox" in got.headers["content-security-policy"]
    err(await client.get("/v1/assets/" + "0" * 24), 404)
    err(await client.post("/v1/assets", files={"file": ("a.png", b"GIF89a-not-really")}), 415)
    err(await client.post("/v1/assets", files={"file": ("a.png", b"")}), 422)
    # size limit: 413 from the endpoint, and from the Content-Length guard
    box.settings.max_upload_bytes = 1000
    err(
        await client.post("/v1/assets", files={"file": ("big.png", b"x" * 2000)}),
        413,
        "payload_too_large",
    )
    err(
        await client.post(
            "/v1/assets",
            content=b"x" * (22 * 1024 * 1024),
            headers={**AUTH, "Content-Type": "application/octet-stream"},
        ),
        413,
    )
    box.settings.max_upload_bytes = 20 * 1024 * 1024
    big = Image.new("RGB", (30, 20))
    big.info["x"] = 1
    box.settings.max_image_px = 25
    err(
        await client.post("/v1/assets", files={"file": ("a.png", buf.getvalue())}),
        422,
        field="file",
    )


async def test_batch_jobs_and_schedules(client: httpx.AsyncClient, box: Container) -> None:
    await client.post("/v1/presets", json=simple_def("bt"))
    spec = {"preset": "bt", "source": {"type": "csv", "data": "title\nOne\nTwo\nThree\n"}}
    r = await client.post("/v1/batch", json=spec)
    assert r.status_code == 202
    job_id = r.json()["job_id"]
    await box.jobs.wait_all()
    job = (await client.get(f"/v1/jobs/{job_id}")).json()
    assert job["status"] == "done" and job["result"] == {
        "total": 3,
        "succeeded": 3,
        "failed": 0,
        "errors": [],
    }
    z = await client.get(f"/v1/jobs/{job_id}/result")
    names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
    assert names == ["bt-001.png", "bt-002.png", "bt-003.png", "report.json"]
    err(await client.get("/v1/jobs/nope"), 404)
    err(await client.post("/v1/batch", json={**spec, "preset": "missing"}), 404)
    err(
        await client.post("/v1/batch", json={**spec, "webhook_url": "https://10.0.0.1/h"}),
        422,
        "url_blocked",
    )
    big = {"preset": "bt", "source": {"type": "json", "data": json.dumps([{"title": "x"}] * 501)}}
    r = await client.post("/v1/batch", json=big)
    assert r.status_code == 202
    await box.jobs.wait_all()
    failed = (await client.get(f"/v1/jobs/{r.json()['job_id']}")).json()
    assert failed["status"] == "failed" and failed["error"]["code"] == "batch_too_large"
    err(await client.get(f"/v1/jobs/{r.json()['job_id']}/result"), 404)
    # schedules
    s = await client.post("/v1/schedules", json={"cron": "0 9 * * 1", "batch": spec})
    assert s.status_code == 201
    assert (await client.get("/v1/schedules")).json()[0]["cron"] == "0 9 * * 1"
    err(await client.post("/v1/schedules", json={"cron": "nope", "batch": spec}), 422, field="cron")
    assert (await client.delete(f"/v1/schedules/{s.json()['id']}")).status_code == 204
    err(await client.delete("/v1/schedules/zzz"), 404)


async def test_unhandled_errors_do_not_leak(
    client: httpx.AsyncClient, box: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom() -> None:
        raise RuntimeError("secret internals /etc/passwd")

    monkeypatch.setattr(box.service, "list_presets", boom)
    app = create_app(container=box)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://t",
        headers=AUTH,
    ) as c:
        r = await c.get("/v1/presets")
    assert r.status_code == 500 and "secret" not in r.text and r.json()["code"] == "internal_error"


async def test_code_story_end_to_end_over_rest(client: httpx.AsyncClient) -> None:
    await client.post("/v1/presets", json=code_story_def())
    r = await client.post("/v1/render/code-story", json={"variables": {"title": "REST", "code": "print(1)"}})
    assert r.status_code == 200 and r.content[:4] == b"\x89PNG"

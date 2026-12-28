"""`studio` command line: preset management and local rendering through the shared service."""

from __future__ import annotations

import asyncio
import base64
import json
import secrets
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Annotated, Any, Literal

import typer

from app.automation.batch import BatchSpec, Source, build_zip, render_rows
from app.core.container import Container
from app.core.errors import StudioError
from app.core.security import hash_key

app = typer.Typer(help="Image Studio CLI", no_args_is_help=True, add_completion=False)
presets_app = typer.Typer(help="Manage presets", no_args_is_help=True)
keys_app = typer.Typer(help="Manage API keys", no_args_is_help=True)
fonts_app = typer.Typer(help="Manage fonts", no_args_is_help=True)
app.add_typer(presets_app, name="presets")
app.add_typer(keys_app, name="keys")
app.add_typer(fonts_app, name="fonts")


def run[T](fn: Callable[[Container], Awaitable[T]]) -> T:
    """Run an async action with a fresh container; print structured errors and exit 1."""

    async def main() -> T:
        box = Container()
        try:
            box.service.seed_presets(box.settings.presets_dir)
            return await fn(box)
        finally:
            await box.stop()

    try:
        return asyncio.run(main())
    except StudioError as e:
        typer.echo(json.dumps(e.to_dict()), err=True)
        raise typer.Exit(1) from e


def parse_vars(items: list[str], vars_file: Path | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if vars_file:
        out.update(json.loads(vars_file.read_text(encoding="utf-8")))
    for item in items:
        key, sep, value = item.partition("=")
        if not sep:
            raise typer.BadParameter(f"expected key=value, got {item!r}")
        if value.startswith("@"):  # @path reads a file; images become data URIs
            path = Path(value[1:])
            raw = path.read_bytes()
            value = (
                f"data:image/png;base64,{base64.b64encode(raw).decode()}"
                if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".svg"}
                else raw.decode("utf-8")
            )
        out[key] = value
    return out


# --------------------------------------------------------------------------- presets
@presets_app.command("list")
def presets_list() -> None:
    async def go(box: Container) -> None:
        for p in box.service.list_presets():
            typer.echo(f"{p['name']}\tv{p['version']}\t{p['description'] or ''}")

    run(go)


@presets_app.command("show")
def presets_show(name: str, version: Annotated[int | None, typer.Option()] = None) -> None:
    async def go(box: Container) -> None:
        typer.echo(json.dumps(box.service.get_definition(name, version), indent=2))

    run(go)


@presets_app.command("schema")
def presets_schema(name: str) -> None:
    async def go(box: Container) -> None:
        typer.echo(json.dumps(box.service.schema(name), indent=2))

    run(go)


@presets_app.command("create")
def presets_create(file: Path) -> None:
    async def go(box: Container) -> None:
        d = box.service.parse_definition(file.read_bytes(), file.name)
        p = box.service.create_preset(d)
        typer.echo(f"created {p.name} v{p.version}")

    run(go)


@presets_app.command("update")
def presets_update(name: str, file: Path) -> None:
    async def go(box: Container) -> None:
        p = box.service.update_preset(name, box.service.parse_definition(file.read_bytes(), file.name))
        typer.echo(f"updated {p.name} to v{p.version}")

    run(go)


@presets_app.command("duplicate")
def presets_duplicate(name: str, new_name: str) -> None:
    async def go(box: Container) -> None:
        p = box.service.duplicate_preset(name, new_name)
        typer.echo(f"created {p.name} v{p.version}")

    run(go)


@presets_app.command("delete")
def presets_delete(name: str) -> None:
    async def go(box: Container) -> None:
        box.service.delete_preset(name)
        typer.echo(f"deleted {name}")

    run(go)


@presets_app.command("export")
def presets_export(
    name: str,
    format: Annotated[str, typer.Option("--format")] = "json",
    out: Annotated[Path | None, typer.Option("--out", "-o")] = None,
) -> None:
    async def go(box: Container) -> None:
        text, _ = box.service.export_preset(name, format)
        if out:
            out.write_text(text, encoding="utf-8")
        else:
            typer.echo(text)

    run(go)


@presets_app.command("import")
def presets_import(
    file: Path,
    name: Annotated[str | None, typer.Option()] = None,
    replace: Annotated[bool, typer.Option()] = False,
) -> None:
    async def go(box: Container) -> None:
        res = box.service.import_file(file.read_bytes(), file.name, name=name, replace=replace)
        typer.echo(f"imported {res['preset']['name']} v{res['preset']['version']}")
        for item in res["report"]["unsupported"]:
            typer.echo(f"  unsupported: {item}", err=True)

    run(go)


# --------------------------------------------------------------------------- render
@app.command()
def render(
    name: str,
    var: Annotated[list[str] | None, typer.Option("--var", "-v", help="key=value or key=@file")] = None,
    vars_file: Annotated[Path | None, typer.Option("--vars-file")] = None,
    out: Annotated[Path, typer.Option("--out", "-o")] = Path("out.png"),
    format: Annotated[str | None, typer.Option("--format")] = None,
    size: Annotated[str | None, typer.Option()] = None,
    quality: Annotated[int, typer.Option()] = 90,
) -> None:
    """Render a preset to a file. The format defaults to the output file extension."""
    fmt = format or out.suffix.lstrip(".") or "png"
    values = parse_vars(var or [], vars_file)

    async def go(box: Container) -> None:
        res = await box.service.render_preset_name(name, values, fmt=fmt, quality=quality, size=size)
        out.write_bytes(res.data)
        typer.echo(f"{out} {res.sha256}")
        for w in res.warnings:
            typer.echo(f"warning: {w['message']} ({w['field']})", err=True)

    run(go)


@app.command()
def batch(
    name: str,
    source: Path,
    out: Annotated[Path, typer.Option("--out", "-o")] = Path("batch.zip"),
    format: Annotated[str, typer.Option("--format")] = "png",
    size: Annotated[str | None, typer.Option()] = None,
) -> None:
    """Render every row of a CSV or JSON file into a ZIP."""
    kind: Literal["csv", "json"] = "csv" if source.suffix.lower() == ".csv" else "json"

    async def go(box: Container) -> None:
        spec = BatchSpec(
            preset=name, format=format, size=size,
            source=Source(type=kind, data=source.read_text(encoding="utf-8")),
        )  # fmt: skip
        files, report = await render_rows(box, spec)
        out.write_bytes(build_zip(files, report))
        bad = [r for r in report if r.get("status") != "ok"]
        typer.echo(f"{out}: {len(files)} files, {len(bad)} failed")
        if bad:
            raise typer.Exit(1)

    run(go)


# --------------------------------------------------------------------------- keys, fonts
@keys_app.command("create")
def keys_create(name: str) -> None:
    """Create an API key. The key is printed once; only its hash is stored."""
    key = "sk_" + secrets.token_urlsafe(32)

    async def go(box: Container) -> None:
        box.store.add_api_key(name, hash_key(key))

    run(go)
    typer.echo(key)


@keys_app.command("list")
def keys_list() -> None:
    async def go(box: Container) -> None:
        for k in box.store.list_api_keys():
            typer.echo(f"{k['id']}\t{k['name']}\t{k['created_at']}")

    run(go)


@keys_app.command("revoke")
def keys_revoke(key_id: int) -> None:
    async def go(box: Container) -> None:
        typer.echo("revoked" if box.store.delete_api_key(key_id) else "not found")

    run(go)


@fonts_app.command("list")
def fonts_list() -> None:
    async def go(box: Container) -> None:
        for f in box.service.list_fonts():
            typer.echo(f"{f['family']}\t{f['weights']}\t{f['format']}\t{'bundled' if f['bundled'] else 'uploaded'}")

    run(go)


@fonts_app.command("add")
def fonts_add(file: Path) -> None:
    async def go(box: Container) -> None:
        typer.echo(json.dumps(box.service.save_font(file.read_bytes(), file.name)))

    run(go)


# --------------------------------------------------------------------------- servers & ops
@app.command()
def serve(
    host: Annotated[str, typer.Option()] = "127.0.0.1",
    port: Annotated[int, typer.Option()] = 8000,
) -> None:
    """Run the REST + MCP (Streamable HTTP) server."""
    import uvicorn

    uvicorn.run("app.api.main:create_app", host=host, port=port, factory=True, log_config=None)


@app.command("mcp-stdio")
def mcp_stdio() -> None:
    """Run the MCP server over stdio (for local agents; no network auth needed)."""
    from app.mcp.server import build_mcp

    box = Container()
    box.service.seed_presets(box.settings.presets_dir)
    build_mcp(box).run(transport="stdio")


@app.command()
def watch(directory: Path) -> None:
    """Watch <directory>/<preset>/*.csv|json and write ZIPs to <directory>/_out."""
    from app.automation.watcher import Watcher

    async def go(box: Container) -> None:
        await Watcher(box, directory).run()

    run(go)


@app.command()
def backup() -> None:
    """Write a consistent backup (database, assets, fonts) and prune old ones."""
    from app.storage.backup import make_backup

    async def go(box: Container) -> None:
        typer.echo(str(make_backup(box.settings, box.store)))

    run(go)


@app.command()
def schema() -> None:
    """Print the JSON Schema of the preset format."""

    async def go(box: Container) -> None:
        typer.echo(json.dumps(box.service.schema(None), indent=2))

    run(go)


if __name__ == "__main__":  # pragma: no cover
    app()
    sys.exit(0)

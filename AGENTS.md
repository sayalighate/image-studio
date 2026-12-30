# AGENTS.md

Guidance for AI coding agents and humans working in this repository.

## What this is

A self-hosted, deterministic social image generator. A preset (JSON/YAML) plus variables render to PNG, JPEG, WebP,
PDF or ZIP through headless Chromium. No AI or LLM runs at render time: the same preset, variables, assets and
renderer version give identical pixels.

## Architecture

```
REST (app/api) ─┐
MCP  (app/mcp)  ├─► app.core.service.Service ─► app.renderer (Builder → HTML → Chromium) ─► app.renderer.encode
CLI  (app/cli) ─┘            │
automation (app/automation) ─┤   storage (app/storage: SQLite, backups)
importers  (app/importers) ──┘   security (app/core/security.py, svg.py, files.py)
```

- `app/core/models.py`: preset schema (Pydantic v2, discriminated union on `type`). Single source of truth.
- `app/core/variables.py`: variable validation and `{{template}}` substitution. Values stay plain text until escaped.
- `app/core/service.py`: the only place that orchestrates work. Adapters (REST, MCP, CLI, batch, scheduler) call it.
- `app/renderer/html.py` + `templates/render.html.j2`: layer to HTML. Jinja2 autoescape is on. Every value that reaches a
  CSS property goes through `app/renderer/css.py` validators.
- `app/renderer/engine.py`: Chromium via Playwright, semaphore (2 parallel), 30 s timeout, offline page (all requests are
  routed to in-memory resources, everything else is aborted).
- Auto-fit and overflow checks run inside the page (`window.__studioRun`), so measurements use the real font.
- `app/core/container.py` wires settings, store, fonts, assets, renderer, service, jobs, keys, limiter.

## Commands

```
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]" && python -m playwright install chromium
ruff check . && ruff format --check .               # lint and format
python -m mypy                                      # strict types for app/
python -m pytest --cov                              # all tests, coverage gate 80%
python -m pytest tests/unit -m "not browser"        # fast tests without Chromium
UPDATE_SNAPSHOTS=1 python -m pytest tests/unit/test_snapshots.py   # refresh visual baselines
python -m app.cli.main serve                        # REST + MCP + UI on :8000
cd ui && npm ci && npm run lint && npm run format:check && npm run typecheck && npm test && npm run build   # web UI checks
cd ui && npm run dev                                # UI dev server, proxies /v1 to :8000
python scripts/bench.py                             # render latency
```

## Conventions

- Python 3.12, type hints everywhere (`mypy --strict` must pass), Ruff for lint and format (line length 120).
- Errors: raise a `StudioError` subclass from `app/core/errors.py` with `message` and `field`. Never return raw
  exception text to clients. HTTP statuses: 401, 404, 409, 413, 415, 422, 429, 501, 504.
- Never silently drop text or substitute fonts. Unknown font, missing glyph and overflow are errors with a field path.
- New outbound HTTP must use `safe_fetch` with a host allowlist from `Settings`. No bare `httpx.get`.
- New CSS values from user input must pass through `app/renderer/css.py`. New HTML must use Jinja autoescape or
  `markupsafe.escape`; never build markup by string concatenation with raw values.
- Uploads: check size, then magic bytes. SVG is sanitised with `app/core/svg.py` before being stored or rendered.
- Secrets come from `STUDIO_*` environment variables. Never commit `.env`, keys or tokens.
- Bump `RENDERER_VERSION` in `app/__init__.py` when a change alters output pixels for unchanged input, and refresh
  snapshots in the same PR.
- Tests: pytest. Browser tests carry the `browser` marker. Add a test for every bug fix and every new layer property.
- Keep REST, MCP and CLI thin. If logic appears in two adapters, move it to the service.

## Where things go

| Task | Location |
| --- | --- |
| New layer type | `models.py` (add to `Layer` union), `html.py` (builder + `build` match), `render.html.j2`, tests |
| New example preset | `presets/<name>.json` (needs a default for every variable, no render warnings; `tests/unit/test_examples.py` checks both and the expected list), then regenerate `docs/examples.jpg` |
| New importer | `app/importers/<name>.py`, dispatch in `dispatch.py`, report unsupported properties, tests |
| New REST route | `app/api/routes.py` calling a `Service` method |
| New MCP tool | `app/mcp/server.py` calling a `Service` method |
| UI change | `ui/src` (api.ts is the only place that talks to the server; keep error handling on `ApiError`), tests in `ui/src/*.test.ts(x)` and `tests/e2e/test_ui.py` |
| New setting | `app/core/config.py` and `.env.example` |

Project skills live in `.claude/skills/` (add-preset, add-importer, release); review agents in `.claude/agents/`.

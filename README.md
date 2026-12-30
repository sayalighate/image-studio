# Image Studio

Self-hosted, deterministic social image generator. Describe an image as a preset (JSON or YAML), pass variables, get
PNG, JPEG, WebP, PDF or ZIP back. REST, MCP and CLI share one service layer and one renderer, so they produce the same
pixels. No AI or LLM runs at render time.

- Sizes: 1080x1080, 1080x1350, 1080x1920, 1600x900
- Layers: background, image, text (auto-fit), code, caption, shape, QR, chart, table
- Code: Pygments themes, window frames, line highlight, diff, carousel auto-split
- 12 example presets in current styles (glassmorphism, neo-brutalism, synthwave, editorial, glitch, bento)
- Web UI at `/ui/`: presets, variables form, live preview, JSON editor, import and download
- Importers: PSD, SVG, Figma API, XMP, CUBE (each reports unsupported properties)
- Automation: magic resize, CSV/JSON/RSS batch, watch folder, cron schedules, signed webhooks

## Quick start

```
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python -m playwright install chromium
python -m app.cli.main keys create my-key          # prints the key once; only a hash is stored
python -m app.cli.main serve                       # http://127.0.0.1:8000
```

Or run the tests: `python -m pytest --cov` (needs Chromium).

Settings come from `STUDIO_*` environment variables or a `.env` file (see `.env.example`). Keys can also be set with
`STUDIO_API_KEYS=key1,key2` (plaintext or `sha256:<hex>`). With no keys configured every `/v1` call and `/mcp` is refused.

## Example presets

Twelve ready-made presets in `presets/` are installed on first start (existing presets are never overwritten). Each one renders
from its defaults, so open it in the UI and just edit the variables.

![Example presets](docs/examples.jpg)

| Preset | Style | Size | Variables |
| --- | --- | --- | --- |
| `aurora-quote` | glassmorphism card on a blurred aurora gradient, serif quote | 1080x1350 | quote, author, role |
| `neo-brutalist-announcement` | thick outlines, hard shadows, loud colours, sticker | 1080x1080 | tag, headline, sub, cta |
| `synthwave-story` | retro sunset with a perspective grid, neon glow | 1080x1920 | title, subtitle, date, place |
| `editorial-cover` | magazine cover: serif headline, italic accent, rules | 1080x1350 | kicker, issue, title, accent, author, date |
| `glitch-terminal` | cyber neon story, chromatic-aberration title, terminal window | 1080x1920 | title, code, language, filename, handle |
| `podcast-cover` | giant condensed type, waveform, bold orange | 1080x1080 | title, episode, host, guest |
| `testimonial-soft` | soft pastel card, five stars, avatar | 1080x1080 | quote, name, role, initials |
| `launch-mesh` | product launch on a warm mesh gradient, glass chips, QR code | 1080x1350 | badge, product, tagline, f1-f3, url, url_label |
| `event-ticket` | perforated ticket with QR code | 1600x900 | event, date, venue, name, ticket_id, url |
| `bento-dashboard` | bento grid with bar, line and donut charts | 1600x900 | title, subtitle, m1_*, m2_*, bars, trend, split |
| `code-carousel` | gradient background, macOS code window, splits into slides | 1080x1350 | title, code, language, filename, highlight, handle |
| `code-story` | the spec example: title and highlighted Python snippet | 1080x1920 | title, code |

How they are built (use the same tricks in your own presets):

- **Blurred colour blobs** are `ellipse` shapes with `filters.blur` (up to 300) and `bleed: true`, which silences the canvas and safe-zone warnings
  for layers that are meant to run off the edge.
- **Glass** is a rounded rectangle with a translucent fill, a 2 px translucent `outline` and a large soft `shadow`.
- **Hard shadows** (neo-brutalism) are `shadow` with `blur: 0` and an offset; **glow** is a `shadow` with no offset and a large blur, also on text.
- **Chromatic aberration** is the same text layer three times, offset left and right in cyan and magenta.
- **Uppercase and letter-spacing** use `transform: "uppercase"` and `letter_spacing`, so poster type does not need pre-processed text.
- **Charts and tables** take their data from variables as text such as `"Mon:42,Tue:58"`, JSON or CSV.
- Presets use the bundled fonts: Inter, JetBrains Mono, Space Grotesk, Syne, Anton and DM Serif Display.

## Web UI
A React + TypeScript app served by the same server at `/ui/` (the root `/` redirects there). Behind a path prefix it is
`https://<host>/<prefix>/ui/`, for example `https://v1nay.duckdns.org/studio/ui/`.

1. Open the page and enter an API key. It is kept in session storage for that tab only and sent as a Bearer token. The page itself is public; every
   API call still needs the key.
2. Pick a preset on the left, or **New** for a starter, or **Import** a JSON, YAML, PSD, SVG, XMP or CUBE file (the unsupported-property report is shown).
3. Fill in the variables on the right. The preview updates about half a second after you stop typing and shows server errors with their field path.
   Preview draws the safe-zone guide when the preset has `safe_zone.show`.
4. Edit the preset JSON in the editor (layers, boxes, fonts, themes). Invalid JSON is reported locally; everything else is validated by the server.
5. Choose **Size** (magic resize) and **Format**, then **Download**. **Save** creates the preset or a new version; **Duplicate**, **Export JSON/YAML** and
   **Delete** work on the selected preset.

Development: `cd ui && npm ci && npm run dev` (proxies `/v1` to `127.0.0.1:8000`). Checks: `npm run lint`, `npm run format:check`, `npm run typecheck`,
`npm test` (Vitest), `npm run build`. The browser test is `tests/e2e/test_ui.py` and needs `ui/dist`. The server serves `ui/dist` when it exists
(`STUDIO_UI_DIR` to change it); the Docker image builds it in a Node stage.

## REST
Authenticate with `Authorization: Bearer <key>` or `X-API-Key`. Errors are `{"code", "message", "field"}` with status
401, 404, 409, 413, 415, 422, 429 (with `Retry-After`), 501 or 504.

```
KEY=sk_...
# create (the spec example is seeded as "code-story")
curl -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d @presets/code-story.json http://localhost:8000/v1/presets

# render to an image
curl -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"variables":{"title":"Ship it","code":"print(1)"},"format":"png"}' \
  http://localhost:8000/v1/render/code-story -o out.png

# JSON (base64 + sha256 + warnings) or Markdown (inline data URI)
curl ... -d '{"variables":{...},"response":"json"}'  http://localhost:8000/v1/render/code-story
curl ... -d '{"variables":{...},"response":"markdown"}' http://localhost:8000/v1/render/code-story
```

Render body: `variables`, `format` (png, jpeg, webp, pdf, zip), `quality`, `size` (magic resize, for example `1080x1350`),
`version`, `response` (`image`, `json`, `markdown`; `Accept` is honoured when omitted).

| Route | Purpose |
| --- | --- |
| `GET, POST /v1/presets` | list, create |
| `GET, PUT, DELETE /v1/presets/{name}` | read (`?version=`), update (new version), delete |
| `POST /v1/presets/{name}/duplicate` | copy to a new name |
| `GET /v1/presets/{name}/export?format=json\|yaml` | export |
| `GET /v1/presets/{name}/versions`, `/schema` | version list, variables JSON Schema |
| `POST /v1/presets/import` | multipart `file`: JSON, YAML, PSD, SVG, XMP, CUBE. Response has a `report` |
| `POST /v1/presets/import/figma` | `{file_key, node_id, name}`; needs `STUDIO_FIGMA_TOKEN` |
| `POST /v1/preview` | render an unsaved preset (`{preset, variables}`), draws safe-zone guides |
| `POST /v1/render/{name}` | render |
| `POST /v1/batch`, `GET /v1/jobs/{id}`, `/jobs/{id}/result` | batch rendering and results (ZIP) |
| `POST, GET, DELETE /v1/schedules` | cron schedules for batches |
| `POST, GET /v1/assets`, `GET /v1/assets/{id}` | upload and fetch images, SVG, LUTs |
| `POST, GET /v1/fonts` | upload TTF/OTF/WOFF2, list fonts |
| `GET /health` | no auth |

`GET /v1/schema` returns the JSON Schema of the preset format. Set `STUDIO_DOCS_ENABLED=true` for `/docs`.

## Preset format

```json
{
  "name": "code-story",
  "version": 1,
  "canvas": {"width": 1080, "height": 1920, "background": "#0f172a"},
  "variables": {
    "title": {"type": "string", "required": true, "max": 80},
    "code": {"type": "string", "required": true}
  },
  "layers": [
    {"type": "text", "value": "{{title}}", "box": [80, 160, 920, 240], "font": "Inter", "size": [40, 88],
     "color": "#ffffff", "align": "center"},
    {"type": "code", "value": "{{code}}", "box": [80, 460, 920, 1100], "language": "python", "theme": "monokai"}
  ]
}
```

- `box` is `[x, y, width, height]`. Layers draw in list order. `size: [min, max]` enables auto-fit; a plain number is fixed.
- Variables: `string` (`max`/`min` are lengths), `number`, `bool`, `image` (asset id, data URI or allowlisted https URL),
  `color`. Brand values are available as `{{brand.colors.name}}` and `{{brand.fonts.name}}`. In carousels, `{{slide}}` and `{{slides}}`.
- Shared layer properties: `opacity`, `rotation`, `shadow`, `outline`, `filters`, `mask`, `visible`, `locked` (needs an `id`).
  Locked layers cannot be changed or removed by `PUT`.
- `safe_zone: {top, right, bottom, left, enforce, show}`: layers outside it produce a warning, or an error with `enforce`.
- Code layer: `language`, `theme`, `frame` (`none`, `macos`, `windows`), `title`, `highlight_lines` (`[3, "5-7"]`),
  `diff`, `line_numbers`, `carousel` (splits across several images, returned as ZIP or multi-page PDF).
- Failures are explicit: text that cannot fit at its minimum size returns 422 `text_overflow`; a font without a needed glyph
  returns `missing_glyph`; an unknown font returns `font_not_found`. Nothing is dropped or substituted.
- Full schema: `python -m app.cli.main schema`.

## MCP

Tools: `list_presets`, `get_preset_schema(name)`, `create_preset(definition)`, `render_image(name, variables, image?, format="png")`.

Streamable HTTP (authenticated with the same API keys), served at `/mcp`:

```json
{ "mcpServers": { "image-studio": {
    "url": "https://studio.example.com/mcp",
    "headers": { "Authorization": "Bearer sk_..." } } } }
```

stdio (local, no network auth):

```json
{ "mcpServers": { "image-studio": {
    "command": "python", "args": ["-m", "app.cli.main", "mcp-stdio"],
    "env": { "STUDIO_DATA_DIR": "/path/to/data" } } } }
```

When served behind a domain add it to `STUDIO_MCP_ALLOWED_HOSTS` (DNS rebinding protection). Tool errors carry the same JSON `{code, message, field}`.

## CLI

```
studio presets list | show NAME | create FILE | update NAME FILE | duplicate NAME NEW | delete NAME
studio presets export NAME --format yaml -o out.yaml
studio presets import file.psd|svg|xmp|cube|json|yaml [--name N] [--replace]
studio render code-story -v title="Hello" -v code=@snippet.py -o out.png [--size 1080x1350]
studio batch code-story rows.csv -o batch.zip
studio keys create NAME | list | revoke ID
studio fonts add Brand.woff2 | list
studio serve | mcp-stdio | watch DIR | backup | schema
```

(`studio` = `python -m app.cli.main`, or the `studio` script after `pip install`.) Values starting with `@` read a file;
image files become data URIs.

## Importers and unsupported properties

Every import returns `report: {converted, unsupported[]}`. Anything not mapped is listed, never dropped silently.

| Format | Maps to | Reported as unsupported (examples) |
| --- | --- | --- |
| SVG | rect, circle, ellipse, line, path, text, embedded raster images, linear and radial gradients, `translate` | filters, masks, clip paths, other transforms, `use`, CSS blocks, external references, per-glyph text positioning |
| PSD | text and pixel layers (pixels become assets), opacity | blend modes, layer effects, masks, clipping, groups (flattened), smart objects and shapes (rasterized), missing fonts |
| Figma | text, rectangle, ellipse, solid and gradient fills, strokes, drop shadows, groups | auto layout, image fills, vectors, rotation, per-corner radii, other effects |
| XMP | Exposure, Contrast, Saturation, grayscale as image filters | every other `crs:` setting (temperature, tint, tone curve, HSL, ...) |
| CUBE | 3D LUT stored as an asset and applied to an `image` layer (`lut`) | 1D LUTs, non-default domains |

Figma needs `STUDIO_FIGMA_TOKEN` and the host `api.figma.com` (the default allowlist).

## Automation

- **Magic resize**: `size` on render, batch and CLI re-lays a preset on another allowed canvas (boxes scale per axis, type by the smaller factor).
- **Batch**: `POST /v1/batch` with `source` of type `csv`, `json` (inline `data`) or `rss` (`url`, host must be in `STUDIO_ALLOWED_RSS_HOSTS`).
  `mapping` maps variables to columns. Max 500 rows. Result is a ZIP with `report.json`. Failed rows do not stop the batch.
- **Webhooks**: `webhook_url` is called when a job ends, signed with `X-Studio-Signature: sha256=<hmac>` using `STUDIO_WEBHOOK_SECRET`;
  3 retries. The host must be in `STUDIO_ALLOWED_WEBHOOK_HOSTS`.
- **Schedules**: `POST /v1/schedules {"cron": "0 9 * * 1", "batch": {...}}` (5 fields, UTC).
- **Watch folder**: set `STUDIO_WATCH_DIR`; drop `*.csv` or `*.json` into `<dir>/<preset-name>/`. ZIPs appear in `<dir>/_out/`,
  inputs move to `_done/` or `_failed/` (with an `.error.txt`).

## Security

- API keys (stored as SHA-256, compared in constant time), per-key rate limit (default 60/min), request body cap.
- Uploads: size cap (20 MB), magic-byte checks, 8000x8000 pixel cap, fonts parsed before they are accepted.
- SVG sanitising by allowlist (scripts, event handlers, external references, `foreignObject`, entities removed).
- HTML escaping everywhere user text reaches markup; CSS values and SVG paths are validated; the render page is offline with a CSP.
- SSRF: outbound requests (image URLs, Figma, RSS, webhooks) need https, an allowlisted host, public IP addresses only, are re-checked on
  every redirect and connect to the vetted IP. Private ranges (10/8, 127/8, 169.254/16, ...) are always blocked.
- No secrets in the repo: use environment variables or `.env` (ignored by git). CI scans for secrets and vulnerable dependencies.

Defaults: upload 20 MB, image 8000x8000, render timeout 30 s, 2 parallel renders, 60 requests/min per key, batch 500 rows.

## Deploy and roll back

1. Server with Docker. Clone the repo to `/opt/image-studio`, copy `.env.example` to `.env`, set `DOMAIN`, keys and allowlists
   (`STUDIO_MCP_ALLOWED_HOSTS` must include the domain).
2. `docker compose -f deploy/compose.yml up -d`. Caddy gets a certificate for `DOMAIN` automatically. The image runs Chromium
   with `--no-sandbox` inside the container; the container is the isolation boundary.
3. Releases: push a tag `vX.Y.Z`. `.github/workflows/release.yml` builds and pushes `ghcr.io/<owner>/image-studio:<tag>` and runs
   `deploy/deploy.sh` on the server over SSH (secrets `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_SSH_KEY`, environment `production`).
   The script backs up, starts the new image, waits for `/health` and rolls back to the previous image if it never becomes healthy.
4. **Rollback**: run the Release workflow manually with `rollback_to=vPREVIOUS`, or on the server `sh deploy/deploy.sh vPREVIOUS`.
   Data is unchanged by a rollback (SQLite schema only adds tables with `IF NOT EXISTS`).

### Shared host (existing Caddy, small server)

Use this when the server already runs its own Caddy/nginx and has little RAM (the reference host has 1 GB RAM, 2 vCPU).
It runs one container, capped at 600 MB, bound to `127.0.0.1` only.

```
# on the server, once
git clone https://github.com/sayalighate/image-studio.git ~/image-studio && cd ~/image-studio
nice -n 19 docker build -f deploy/Dockerfile -t image-studio:latest .   # ~25 min on 1 GB RAM; run it in tmux/nohup
sh deploy/run-shared-host.sh v1nay.duckdns.org 8110                      # creates .env with a new API key (mode 600)
```

Add a route in the proxy (needs root; keep the existing sites unchanged), then reload it. For Caddy, inside the site block:

```
handle_path /studio/* {
    reverse_proxy 127.0.0.1:8110
}
```

The public URL is then `https://<host>/studio/` (for example `https://v1nay.duckdns.org/studio/health`).
`run-shared-host.sh` sets `STUDIO_MCP_ALLOWED_HOSTS` to include the host. Without it `/mcp` answers 421.

Without root, `sh deploy/caddy-runtime-route.sh v1nay.duckdns.org 8110 studio` adds the same route through Caddy's admin API (it finds the
site's route index itself). **It is lost every time Caddy reloads from its Caddyfile** (this already happened once when other routes were added),
so add the block above to the Caddyfile for a permanent route. Remove the runtime route with `curl -X DELETE http://127.0.0.1:2019/id/image-studio`.

**Update to a new version**

```
cd ~/image-studio && git pull
nice -n 19 docker build -f deploy/Dockerfile -t image-studio:latest .   # cached layers make this fast unless dependencies changed
sh deploy/run-shared-host.sh v1nay.duckdns.org 8110                      # recreates the container; data volume and API key are kept
curl -s http://127.0.0.1:8110/health
```

Roll back: tag each build (`-t image-studio:<git-sha>`) and run `STUDIO_IMAGE=image-studio:<old-sha> sh deploy/run-shared-host.sh ...`.
Data lives in the `image-studio-data` Docker volume and is not touched by updates. Back it up with `docker exec image-studio python -m app.cli.main backup`
(archives land in the volume under `backups/`).

Notes for small hosts: renders run one at a time (`STUDIO_MAX_PARALLEL_RENDERS=1`). The first render after a start can take about 14 s
(cold fonts and swap), later renders about 2 s. Build on a bigger machine or in CI and pull the image if the server is under memory pressure.

### Using the hosted instance

Get the API key from the server (it is never printed by the scripts):

```
ssh vinay@129.203.159.77 "grep STUDIO_API_KEYS ~/image-studio/.env"
```

```
BASE=https://v1nay.duckdns.org/studio
KEY=sk_...                                    # the value from .env

curl $BASE/health                             # no key needed
curl -H "Authorization: Bearer $KEY" $BASE/v1/presets

# render the bundled preset to a PNG
curl -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"variables":{"title":"Hello","code":"print(1)"}}' \
  $BASE/v1/render/code-story -o out.png

# other sizes and formats
curl ... -d '{"variables":{...},"size":"1080x1350","format":"webp"}' $BASE/v1/render/code-story -o out.webp

# add your own preset, then render it
curl -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" -d @my-preset.json $BASE/v1/presets
```

Open the web UI at `https://v1nay.duckdns.org/studio/ui/` and sign in with the same key.

Behind a path prefix, MCP clients use `https://v1nay.duckdns.org/studio/mcp`:

```json
{ "mcpServers": { "image-studio": {
    "url": "https://v1nay.duckdns.org/studio/mcp",
    "headers": { "Authorization": "Bearer sk_..." } } } }
```

CLI on the server (uses the same data volume): `docker exec -it image-studio python -m app.cli.main presets list`.
Create more keys with `docker exec image-studio python -m app.cli.main keys create <name>`; the key is printed once.

### Backups

`studio backup` (also run daily by the `backup` service in Compose) writes `data/backups/studio-<UTC>.tar.gz` with a consistent SQLite
snapshot, assets and uploaded fonts, and keeps the newest `STUDIO_BACKUP_KEEP` (7). Restore: stop the app, then
`python -c "from pathlib import Path; from app.storage.backup import restore; restore(Path('studio-....tar.gz'), Path('data'))"`.

## Determinism and performance

Same preset, variables, assets and renderer version give identical bytes. Chromium (via the pinned Playwright version and Docker image),
fonts and encoders are pinned; renders use a fixed viewport, scale factor 1, no animations. Snapshot baselines are per platform.

Measured with `python scripts/bench.py` on a Windows laptop (18 logical CPUs, Chromium already running): first render 0.28 s,
warm median 0.23 s, p95 0.24 s, browser start 0.39 s. Measured on the 1 GB RAM / 2 vCPU shared server (container limited to 1.5 CPU and 600 MB), warm renders: simple presets such as
`neo-brutalist-announcement` about 1 s; presets with several large `filters.blur` blobs (`aurora-quote`, `launch-mesh`, `synthwave-story`)
4 to 14 s, which is under the 30 s timeout but well over 3 s. Blur on large layers is the dominant cost. To speed a preset up on a small host,
use fewer or smaller blurred blobs, or a smaller `blur` radius. The 3 s target on a dedicated 2 vCPU / 4 GB host has **not** been measured yet.

## Project layout

```
app/{api,mcp,cli,core,renderer,importers,automation,storage}   ui/ (React + Vite)   templates/  presets/  fonts/  deploy/  scripts/
tests/{unit,e2e,snapshots}   .claude/{skills,agents}   .github/workflows/
```

See `AGENTS.md` (architecture and conventions), `CONTRIBUTING.md` and `CHANGELOG.md`.

## Fonts and licences

Inter, JetBrains Mono, Space Grotesk, Syne, Anton and DM Serif Display (SIL OFL 1.1, licence files in `fonts/`) are bundled. Noto Color Emoji is installed in the Docker image from apt;
locally run `python scripts/fetch_fonts.py` or Chromium uses the system emoji font.

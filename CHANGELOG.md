# Changelog

All notable changes to this project are documented here. Format: [Keep a Changelog](https://keepachangelog.com),
versions follow [SemVer](https://semver.org).

## [Unreleased]

### Added
- 11 example presets (aurora glass quote, neo-brutalist announcement, synthwave story, editorial cover, glitch terminal, podcast cover, soft testimonial, launch mesh, event ticket, bento dashboard, code carousel); `code-story` now has default values. Gallery in `docs/examples.jpg`.
- Fonts: Space Grotesk, Syne, Anton, DM Serif Display (OFL).
- Text layers: `transform` (uppercase, lowercase, capitalize). Layers: `bleed` flag for decorative layers that may leave the canvas or safe zone without a warning.
- Blur filter limit raised from 100 to 300; empty entries in `highlight_lines` are ignored.
- Web UI (React, TypeScript, Vite) at `/ui/`: preset list, variables form, live preview, JSON editor, import with unsupported-property report, save with versions, duplicate, export, delete and download. Vitest unit tests, ESLint, Prettier, and a Playwright browser test.
- `deploy/run-shared-host.sh` and README sections for running behind an existing reverse proxy on a small host, using and updating the hosted instance.

### Fixed
- Shadows and outlines on ellipses and rounded rectangles were drawn as squares; they now follow the shape (`RENDERER_VERSION` 2).
- Docker image: install `python3-venv`, and install the package in editable mode so templates, fonts and presets resolve.
- CI: `pip-audit` no longer uses `--strict` (it failed on the project's own editable install).

## [0.1.0] - 2026-12-28

### Added
- Preset schema (Pydantic v2) with `{{variables}}`, brand kit, safe zones, locked layers and per-preset versions.
- Layers: background, image, text (auto-fit), code (Pygments themes, window frames, line highlight, diff, carousel
  auto-split), caption, shape, QR, chart (bar, line, pie, donut) and table.
- Design: gradients, masks, shadows, outlines, CSS filters, `.cube` LUTs.
- Fonts: bundled Inter and JetBrains Mono, TTF/OTF/WOFF2 upload, emoji and Unicode, glyph checks (no silent fallback).
- Renderer: headless Chromium (Playwright 1.66.1) with an offline page, 2 parallel renders, 30 s timeout, bounded queue.
- Output: PNG, JPEG, WebP, PDF and ZIP, deterministic.
- REST API under `/v1`: preset CRUD, duplicate, versions, export, import (JSON, YAML, PSD, SVG, XMP, CUBE, Figma),
  preview, render (image, JSON or Markdown), batch, jobs, schedules, assets, fonts, `/health`.
- MCP server (official SDK): `list_presets`, `get_preset_schema`, `create_preset`, `render_image` over authenticated
  Streamable HTTP and stdio.
- CLI (`studio`): presets, render, batch, keys, fonts, serve, mcp-stdio, watch, backup.
- Automation: magic resize, CSV/JSON/RSS batch, watch folder, cron scheduling, signed webhooks.
- Security: API keys (hashed), per-key rate limit, upload checks, SVG sanitiser, HTML/CSS escaping, SSRF guard with host
  allowlists, structured logs.
- Docker image, Compose with Caddy (HTTPS), backups, GitHub Actions for CI and tagged releases.

# Contributing

## Setup

```
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python -m playwright install chromium
pre-commit install
```

Python 3.12 is the supported version (CI and Docker use it). Install Noto Color Emoji
(`apt install fonts-noto-color-emoji`, or `python scripts/fetch_fonts.py`) for emoji tests.

## Before you open a PR

```
ruff check . && ruff format --check .
python -m mypy
python -m pytest --cov            # needs Chromium; coverage must stay >= 80%
```

Web UI (Node 22): `cd ui && npm ci && npm run lint && npm run format:check && npm run typecheck && npm test && npm run build`.
Build it before running `tests/e2e/test_ui.py` (the test is skipped when `ui/dist` is missing).

CI runs the same checks plus a dependency scan (`pip-audit`), a secret scan (gitleaks) and a Docker build.

## Rules

- Read `AGENTS.md` for architecture and conventions.
- One change per PR. Add or update tests for every behaviour change. Bug fixes need a test that fails without the fix.
- Visual changes: refresh snapshots (`UPDATE_SNAPSHOTS=1 python -m pytest tests/unit/test_snapshots.py`), look at the diff
  of the PNGs, and say in the PR why they changed. Bump `RENDERER_VERSION` if pixels change for unchanged input.
- Snapshots are per platform (`tests/snapshots/<platform>/`). Linux baselines come from the "Update Linux snapshots" workflow.
- Never commit secrets, `.env`, API keys, tokens or customer data. Use `.env.example` for new settings.
- Update `CHANGELOG.md` under "Unreleased".

## Commit style

Short imperative subject, body explains why. Example: `Reject SVG href values that are not data URIs`.

## Reporting security issues

Do not open a public issue. Email the maintainer or use GitHub private vulnerability reporting.

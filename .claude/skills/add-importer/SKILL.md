---
name: add-importer
description: Add an importer that converts a file format into a preset and reports unsupported properties. Use when asked to support a new import type.
---

# Add an importer

1. Create `app/importers/<format>.py` with a function returning `ImportResult(preset: dict, report: ImportReport)`.
   - Use `fit_canvas(w, h)` from `common.py` to pick one of the four canvas sizes and scale coordinates (`Fit.box`).
   - Map to existing layer types only. Anything you cannot map goes to `report.unsupported("what and where")`. Never drop
     it silently. Increment `report.converted` per mapped item.
   - Untrusted input: parse XML with `defusedxml`, cap sizes, sanitise SVG with `app/core/svg.py`, never `eval`.
   - Fonts: use `DEFAULT_FONT` and report unknown families; do not invent fonts.
   - Binary payloads (images, LUTs) must be stored through the `save_asset` callback, not inlined as huge data URIs.
   - Network access (like Figma) must use `safe_fetch` with a host allowlist from `Settings`.
2. Register it in `app/importers/dispatch.py` (extension plus magic-byte check, raise `UnsupportedMediaError` on mismatch) and add
   the extension to `SUPPORTED`.
3. The result must pass `Preset.model_validate`: tests call `parse_preset(result.preset)`.
4. Tests in `tests/unit/test_importers.py`: a happy path, every report entry, malformed input, and a hostile input case.
5. Document the format and its unsupported properties in README under "Importers" and add a CHANGELOG line.

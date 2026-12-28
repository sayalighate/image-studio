---
name: add-preset
description: Add a new bundled preset to presets/ (JSON), with variables, a test and a snapshot. Use when asked to create a new template, layout or social image preset.
---

# Add a preset

1. Pick a name matching `^[a-z0-9][a-z0-9_-]{0,62}$` and a canvas from: 1080x1080, 1080x1350, 1080x1920, 1600x900.
2. Create `presets/<name>.json`. Start from `presets/code-story.json`. Rules:
   - `box` is `[x, y, width, height]`. `size: [min, max]` enables auto-fit for text.
   - Declare every `{{variable}}` under `variables` (`string`, `number`, `bool`, `image`, `color`) with `required`, `max`, `default` as needed.
   - Brand values: define `brand.colors` / `brand.fonts` and reference `{{brand.colors.primary}}`.
   - Fonts must exist (`python -m app.cli.main fonts list`). Never rely on a fallback font.
   - Keep important layers inside the safe zone. Set `safe_zone` for story formats (top and bottom around 250 px).
   - Give layers an `id` if they should be lockable (`"locked": true` needs an id).
3. Validate and render locally:
   ```
   python -m app.cli.main presets create presets/<name>.json
   python -m app.cli.main render <name> -v title="Hello" -o out.png
   ```
   Look at `out.png`. Try a very long value for each text variable: it must shrink to fit or fail with `text_overflow`.
4. Add a case to `CASES` in `tests/unit/test_snapshots.py`, then `UPDATE_SNAPSHOTS=1 python -m pytest tests/unit/test_snapshots.py`.
   Review the new PNG in `tests/snapshots/<platform>/` before committing.
5. Run `ruff check . && python -m pytest tests/unit`. Add a CHANGELOG line under "Unreleased".

Seeded presets are only inserted when absent, so changing an existing file needs a new version through `PUT /v1/presets/<name>`.

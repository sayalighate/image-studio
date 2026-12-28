"""Measure single render latency. Usage: python scripts/bench.py [runs]

Reports cold (first render after browser start) and warm timings with the render cache disabled, so each run
performs a real Chromium render. Run it inside the Docker image limited to 2 CPUs / 4 GB to check the 3 s target.
"""

from __future__ import annotations

import asyncio
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

from app.core.config import ROOT, Settings
from app.core.container import Container

CODE = "def add(a, b):\n    return a + b\n" * 6


async def main(runs: int) -> None:
    box = Container(Settings(data_dir=Path(tempfile.mkdtemp())))
    t0 = time.perf_counter()
    await box.start(seed=False)
    startup = time.perf_counter() - t0
    box.service.create_preset(json.loads((ROOT / "presets" / "code-story.json").read_text(encoding="utf-8")))
    times: list[float] = []
    for i in range(runs):
        box.service._cache.clear()
        t = time.perf_counter()
        await box.service.render_preset_name(
            "code-story", {"title": f"Benchmark title that wraps onto two lines {i}", "code": CODE}
        )
        times.append(time.perf_counter() - t)
    await box.stop()
    warm = sorted(times[1:]) or times
    print(f"browser start: {startup:.2f}s")
    print(f"first render:  {times[0]:.2f}s")
    print(
        f"warm median:   {statistics.median(warm):.2f}s  p95: {warm[int(len(warm) * 0.95) - 1]:.2f}s  (n={len(warm)})"
    )


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 20))

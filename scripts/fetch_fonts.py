"""Download the optional Noto Color Emoji font (25 MB, OFL) into fonts/.

The Docker image installs it from apt instead (fonts-noto-color-emoji). Locally, Chromium falls back to the
system emoji font if this file is absent; snapshots are only reproducible with the pinned font.
"""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

URL = "https://github.com/google/fonts/raw/main/ofl/notocoloremoji/NotoColorEmoji-Regular.ttf"
DEST = Path(__file__).resolve().parents[1] / "fonts" / "NotoColorEmoji.ttf"


def main() -> int:
    if DEST.exists():
        print(f"{DEST} already exists")
        return 0
    with urllib.request.urlopen(URL, timeout=120) as resp:
        data = resp.read()
    if data[:4] not in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
        print("download is not a font file", file=sys.stderr)
        return 1
    DEST.write_bytes(data)
    print(f"wrote {DEST} sha256={hashlib.sha256(data).hexdigest()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Import result and the unsupported-property report shared by all importers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ImportReport:
    converted: int = 0
    unsupported_items: list[str] = field(default_factory=list)

    def unsupported(self, what: str) -> None:
        if what not in self.unsupported_items:
            self.unsupported_items.append(what)

    def to_dict(self) -> dict[str, Any]:
        return {"converted": self.converted, "unsupported": sorted(self.unsupported_items)}


@dataclass
class ImportResult:
    preset: dict[str, Any]
    report: ImportReport
    assets: list[dict[str, Any]] = field(default_factory=list)

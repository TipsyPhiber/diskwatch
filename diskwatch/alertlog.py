"""Append-only JSONL writer with size-based rotation for alert records."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

from .detector import Alert


class AlertLog:
    """One alert per line. Rotates when the active file reaches max_bytes."""

    def __init__(
        self,
        path: str | Path,
        max_bytes: int = 50 * 1024 * 1024,
        backup_count: int = 5,
    ):
        self.path = Path(path)
        self.max_bytes = max_bytes
        self.backup_count = max(0, backup_count)
        if self.path.parent and str(self.path.parent) not in ("", "."):
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = self.path.open("a", encoding="utf-8")

    def write(self, alert: Alert) -> None:
        line = json.dumps(alert.to_dict(), separators=(",", ":")) + "\n"
        self._fh.write(line)
        self._fh.flush()
        if self._fh.tell() >= self.max_bytes:
            self._rotate()

    def _backup_path(self, idx: int) -> Path:
        return self.path.with_name(self.path.name + f".{idx}")

    def _rotate(self) -> None:
        self._fh.close()
        if self.backup_count == 0:
            self.path.unlink(missing_ok=True)
        else:
            oldest = self._backup_path(self.backup_count)
            if oldest.exists():
                oldest.unlink()
            for i in range(self.backup_count - 1, 0, -1):
                src = self._backup_path(i)
                if src.exists():
                    src.replace(self._backup_path(i + 1))
            if self.path.exists():
                self.path.replace(self._backup_path(1))
        self._fh = self.path.open("a", encoding="utf-8")

    def close(self) -> None:
        if not self._fh.closed:
            self._fh.close()

    def __enter__(self) -> "AlertLog":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


def read_alerts(path: str | Path) -> Iterator[dict]:
    """Yield alert records from a JSONL file (skipping any malformed lines)."""
    p = Path(path)
    if not p.exists():
        return
    with p.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue

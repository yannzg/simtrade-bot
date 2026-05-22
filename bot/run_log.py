from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class RunLogger:
    """Append-only JSONL audit log under artifacts/."""

    def __init__(self, path: Path | None) -> None:
        self._path = path
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)

    def event(self, kind: str, **fields: Any) -> None:
        if self._path is None:
            return
        row = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "kind": kind,
            **fields,
        }
        with self._path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def make_run_log_path(id_simulation: str | None) -> Path | None:
    if not id_simulation:
        return None
    return Path("artifacts") / f"run-{id_simulation}.jsonl"


def news_source_from_reason(reason: str) -> str:
    """Classify news decision provenance for JSONL / postmortem."""
    r = reason or ""
    if "news(rule:" in r:
        return "rule"
    if "news(vertex)" in r or "news(llm)" in r:
        return "llm"
    if r.startswith("news:") or r.startswith("news("):
        return "hold"
    return "other"

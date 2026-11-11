"""Structured log: one JSON line per decision, in media/<id>/_review/script_log.jsonl."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


def event(d: Path, kind: str, **data) -> None:
    log = d / "_review" / "script_log.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "kind": kind, **data},
                           ensure_ascii=False, default=str) + "\n")

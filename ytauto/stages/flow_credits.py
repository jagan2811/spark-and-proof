"""Google Flow credit ledger, one per video: media/<id>/_review/flow_credits.json, with a budget (default 800).

Every generation is recorded with its credits and outcome: ok (kept), failed (Flow produced nothing usable) or rejected
(the clip failed the relevance check, so the line was remade). Credits are never guessed: the cost is what Flow showed
for that generation, passed in by you (manual clips) or read from Flow's screen (automatic). `allowed` is the gate an
automatic run must pass before it starts another generation."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

BUDGET = 800
OUTCOMES = ("ok", "failed", "rejected")


def _file(d: Path) -> Path:
    return d / "_review" / "flow_credits.json"


def load(d: Path) -> dict:
    f = _file(d)
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    return {"budget": BUDGET, "entries": []}


def record(d: Path, line: int, credits: int, outcome: str = "ok", note: str = "", mode: str = "manual") -> dict:
    """Add one generation. `line` is the script line; `mode` is manual or auto."""
    if outcome not in OUTCOMES:
        raise ValueError(f"outcome must be one of {OUTCOMES}")
    if credits < 0:
        raise ValueError("credits can't be negative")
    data = load(d)
    data["entries"].append({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "line": line,
                            "credits": credits, "outcome": outcome, "mode": mode, "note": note})
    (d / "_review").mkdir(parents=True, exist_ok=True)
    _file(d).write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    return data


def mark_rejected(d: Path, line: int) -> None:
    """The latest 'ok' generation for this line failed the relevance check: its credits are now spent on a reject."""
    data = load(d)
    for e in reversed(data["entries"]):
        if e["line"] == line and e["outcome"] == "ok":
            e["outcome"] = "rejected"
            (d / "_review").mkdir(parents=True, exist_ok=True)
            _file(d).write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
            return


def renumber(d: Path, moved: dict[int, int]) -> int:
    """The script's lines were cut, added or moved (realign.run): every entry follows its line to its new number.
    An entry whose line was cut keeps its old number as `cut_line` and `line` None: those credits were spent and
    still count towards the budget, but no longer belong to a line. Returns how many entries changed."""
    f = _file(d)
    if not f.exists():
        return 0
    data, changed = load(d), 0
    for e in data["entries"]:
        old = e.get("line")
        if not isinstance(old, int):
            continue
        if old in moved:
            if moved[old] != old:
                e["line"], changed = moved[old], changed + 1
        else:
            e["line"], e["cut_line"], changed = None, old, changed + 1
    f.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    return changed


def summary(d: Path) -> dict:
    data = load(d)
    es = data["entries"]
    spent = sum(e["credits"] for e in es)
    current = [e for e in es if isinstance(e.get("line"), int)]   # entries of lines the script still has
    per_line: dict[int, int] = {}
    for e in current:
        per_line[e["line"]] = per_line.get(e["line"], 0) + e["credits"]
    wasted = [e for e in es if e["outcome"] in ("failed", "rejected")]
    cut = [e for e in es if e.get("line") is None]
    return {"budget": data["budget"], "spent": spent, "remaining": data["budget"] - spent, "generations": len(es),
            "kept_clips": len({e["line"] for e in current if e["outcome"] == "ok"}), "per_line": per_line,
            "wasted": [{"line": e.get("line"), "credits": e["credits"], "outcome": e["outcome"]} for e in wasted],
            "wasted_credits": sum(e["credits"] for e in wasted),
            "cut": [{"cut_line": e.get("cut_line"), "credits": e["credits"], "outcome": e["outcome"]} for e in cut],
            "cut_credits": sum(e["credits"] for e in cut)}


def allowed(d: Path, cost: int) -> bool:
    """True if one more generation costing `cost` credits stays within the budget."""
    return summary(d)["remaining"] >= cost


def report(d: Path) -> str:
    s = summary(d)
    out = [f"Flow credits: {s['spent']} of {s['budget']} used, {s['remaining']} left",
           f"Generations: {s['generations']} ({s['kept_clips']} lines with a kept clip)",
           f"Failed or rejected generations: {len(s['wasted'])}, {s['wasted_credits']} credits"]
    if s["per_line"]:
        out.append("Per line: " + ", ".join(f"{k}: {v}" for k, v in sorted(s["per_line"].items())))
    for w in s["wasted"]:
        out.append(f"  line {'(cut)' if w['line'] is None else w['line']}: {w['outcome']}, {w['credits']} credits")
    if s["cut"]:
        out.append(f"Generations for lines since cut from the script: {len(s['cut'])}, {s['cut_credits']} credits")
    return "\n".join(out)

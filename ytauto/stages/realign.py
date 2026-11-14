"""Keeps everything stored per script line pointing at the right line when lines are cut, added or moved.

Flow clips (ai_clips/line_NNN.mp4), their prompts (ai_clips/prompts.json), explainer cards (graphics.json) and
footage that passed review (_review/footage_ok.json) and the Flow credit ledger (_review/flow_credits.json) are all
numbered by line. Every line has a permanent id
(ScriptLine.id); _review/lines.json records which ids the files were numbered for. When the script's ids differ,
`run` renumbers every one of those files at once: a clip follows its line to the line's new number, and the clip
of a line that was cut goes to ai_clips/unused/. Nothing is deleted.

Called at the start of production, so it covers every way a script can change (rewrites, a fix pass, an edit).
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from ..schemas import Script

CLIP = re.compile(r"^line_(\d{3})\.mp4$")


def _load(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _save(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


def mapping(old_ids: list[str], new_ids: list[str]) -> tuple[dict[int, int], list[int]]:
    """Old line number -> new line number for every line that is still there, and the old numbers of cut lines."""
    where = {i: n for n, i in enumerate(new_ids)}
    moved = {o: where[i] for o, i in enumerate(old_ids) if i in where}
    return moved, [o for o, i in enumerate(old_ids) if i not in where]


def run(d: Path, script: Script) -> str:
    """Renumbers the per-line files if the script's lines changed since they were numbered. Returns a one-line
    summary of what moved, or "" when nothing needed to change."""
    record = d / "_review" / "lines.json"
    new_ids = [l.id for l in script.lines()]
    if not all(new_ids):
        raise ValueError("every script line needs an id before its files can be renumbered (script.ensure_ids)")
    old_ids = _load(record, None)
    if old_ids is None:          # first production of this video (or one from before ids): the files match now
        _save(record, new_ids)
        return ""
    if old_ids == new_ids:
        return ""
    moved, cut = mapping(old_ids, new_ids)
    changed = {o: n for o, n in moved.items() if o != n}
    notes = []

    clips = d / "ai_clips"
    if clips.exists():
        files = {int(m[1]): f for f in clips.iterdir() if (m := CLIP.match(f.name))}
        staged = []
        for o, f in files.items():
            if o in cut or o not in moved:
                (clips / "unused").mkdir(exist_ok=True)
                target = clips / "unused" / f.name
                k = 1
                while target.exists():
                    target = clips / "unused" / f"{f.stem}_{k}.mp4"
                    k += 1
                shutil.move(str(f), str(target))
                notes.append(f"{f.name} -> unused/{target.name}")
            elif o in changed:
                tmp = f.with_name(f.name + ".renumbering")   # two steps, so 005->004 can't overwrite 004 before it moves
                f.rename(tmp)
                staged.append((tmp, clips / f"line_{changed[o]:03d}.mp4"))
        for tmp, final in staged:
            tmp.rename(final)
            notes.append(f"{tmp.name.split('.')[0]}.mp4 -> {final.name}")
        prompts = clips / "prompts.json"
        if prompts.exists():
            old = _load(prompts, {})
            kept, gone = {}, {}
            for key, text in old.items():
                m = re.match(r"line_(\d{3})$", key)
                o = int(m[1]) if m else None
                if o is not None and o in moved:
                    kept[f"line_{moved[o]:03d}"] = text
                elif o is not None:
                    gone[key] = text
                else:
                    kept[key] = text
            _save(prompts, kept)
            if gone:
                _save(clips / "unused" / "prompts.json", _load(clips / "unused" / "prompts.json", {}) | gone)
        needed = clips / "NEEDED.md"
        if needed.exists():   # written for the old numbers; the next run writes it again if clips are still needed
            shutil.move(str(needed), str(d / "_review" / "NEEDED_before_renumbering.md"))
            notes.append("NEEDED.md set aside (old numbers)")

    cards = d / "graphics.json"
    if cards.exists():
        g = _load(cards, {})
        lines = {}
        for key, spec in (g.get("lines") or {}).items():
            o = int(key)
            if o in moved:
                lines[str(moved[o])] = spec | {"line": moved[o]}
            else:
                notes.append(f"card for cut line {o} dropped")
        g["lines"] = lines
        _save(cards, g)

    ok = d / "_review" / "footage_ok.json"
    if ok.exists():
        keys = []
        for k in _load(ok, []):
            line, _, source = k.partition(":")
            if line.isdigit() and int(line) in moved:
                keys.append(f"{moved[int(line)]}:{source}")
        _save(ok, sorted(keys))

    from . import flow_credits   # the ledger owns its format; it follows the lines the same way
    if n := flow_credits.renumber(d, moved):
        notes.append(f"{n} Flow credit entr{'y' if n == 1 else 'ies'} renumbered")

    _save(record, new_ids)
    return (f"lines renumbered ({len(changed)} moved, {len(cut)} cut, {len(new_ids) - len(moved)} new)"
            + (": " + "; ".join(notes[:12]) if notes else ""))

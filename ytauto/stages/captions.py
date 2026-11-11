"""Stage 4b: SRT captions and YouTube chapters from word timings."""
from __future__ import annotations

from pathlib import Path

from ..schemas import Script

MAX_WORDS = 4        # short chunks read well as burned-in captions
MAX_SECONDS = 1.8
MAX_GAP = 0.6        # shorter gaps between cues are closed


def _ts(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(timings: dict, out: Path) -> int:
    """Group words into short cues without crossing a script-line boundary. Returns the cue count."""
    line_ends = sorted(l["end"] for l in timings["lines"])
    cues, chunk = [], []
    for w in timings["words"]:
        chunk.append(w)
        crosses_line = any(chunk[0]["start"] < e <= w["end"] for e in line_ends)
        if len(chunk) >= MAX_WORDS or w["end"] - chunk[0]["start"] >= MAX_SECONDS or crosses_line:
            cues.append(chunk)
            chunk = []
    if chunk:
        cues.append(chunk)
    blocks = []
    for i, c in enumerate(cues):
        end = c[-1]["end"]
        # Hold each cue until the next one unless there is a real pause, so captions don't flicker.
        if i + 1 < len(cues) and cues[i + 1][0]["start"] - end < MAX_GAP:
            end = cues[i + 1][0]["start"]
        blocks.append(f"{i + 1}\n{_ts(c[0]['start'])} --> {_ts(end)}\n{' '.join(w['w'] for w in c)}\n")
    out.write_text("\n".join(blocks), encoding="utf-8")
    return len(cues)


def chapters(script: Script, timings: dict) -> list[tuple[str, str]]:
    """(timestamp, heading) per section. YouTube needs the first at 0:00, 3+ chapters, each 10s+."""
    starts = {}
    for l in timings["lines"]:
        starts.setdefault(l["section"], l["start"])
    out, last = [], -10.0
    for i, section in enumerate(script.sections):
        t = 0.0 if i == 0 else starts.get(i, 0.0)
        if t - last < 10:
            continue
        m, s = divmod(int(t), 60)
        out.append((f"{m}:{s:02d}", section.heading))
        last = t
    return out if len(out) >= 3 else []

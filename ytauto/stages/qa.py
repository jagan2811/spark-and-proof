"""Stage 5: technical QA gate on the rendered file. Pass/fail checks, not opinions."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from ..config import Config
from ..media_tools import TIMEOUT_S, measure_loudness, probe, run


def _loudness(path: Path, target: float) -> float:
    return float(measure_loudness(path, target)["input_i"])


def _silences(path: Path, min_seconds: float = 1.5) -> int:
    # aresample=async=1 turns missing audio packets into the silence a player would play.
    proc = run(["ffmpeg", "-hide_banner", "-i", str(path), "-af", f"aresample=async=1,silencedetect=noise=-40dB:d={min_seconds}",
                "-f", "null", "-"])
    return len(re.findall(r"silence_end", proc.stderr))


def _audio_seconds(path: Path) -> float:
    """Seconds of audio actually decoded from the file, as opposed to the stream's end time
    (a packet before a timestamp jump still claims to last until the next one)."""
    try:
        proc = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar", "8000",
                               "-f", "s16le", "-"], capture_output=True, timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired as e:   # a stage error, never a guessed length
        raise RuntimeError(f"decoding the audio of {path.name} did not finish within {TIMEOUT_S // 60} minutes") from e
    return len(proc.stdout) / 2 / 8000


def check(cfg: Config, video_dir: Path, expected_seconds: float) -> dict:
    r = cfg.settings["render"]
    final = video_dir / "final.mp4"
    checks = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    if not final.exists():
        add("file", False, "final.mp4 missing")
        return {"passed": False, "checks": checks}
    info = probe(final)
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    length = float(info["format"]["duration"])

    add("video_stream", v and v["width"] == r["width"] and v["height"] == r["height"],
        f"{v and v['width']}x{v and v['height']}")
    add("audio_stream", a is not None, a["codec_name"] if a else "none")
    add("duration", abs(length - expected_seconds) <= max(2.0, 0.03 * expected_seconds),
        f"{length:.1f}s rendered vs {expected_seconds:.1f}s of voice")
    lufs = _loudness(final, r["target_lufs"])
    add("loudness", abs(lufs - r["target_lufs"]) <= 1.0, f"{lufs:.1f} LUFS (target {r['target_lufs']})")
    if a:
        heard = _audio_seconds(final)
        add("audio_continuity", heard >= length - 0.5, f"{heard:.1f}s of audio in {length:.1f}s (gaps play as silence)")
    gaps = _silences(final)
    add("dead_air", gaps == 0, f"{gaps} silence(s) longer than 1.5s")
    srt = video_dir / "captions.srt"
    add("captions", srt.exists() and srt.stat().st_size > 0, "captions.srt present" if srt.exists() else "missing")
    if not cfg.dry_run:
        f = cfg.niche["format"]   # the intro and the outro add a few seconds to the narration
        lo, hi = f["min_minutes"] * 60 - 15, f["max_minutes"] * 60 + 30
        add("target_length", lo <= length <= hi,
            f"{length / 60:.1f} min (allowed {f['min_minutes']}-{f['max_minutes']}, target {f['target_minutes']})")
    return {"passed": all(c["ok"] for c in checks), "checks": checks}

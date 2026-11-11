"""Small ffmpeg/ffprobe helpers shared by the media stages."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path


def require_ffmpeg() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise RuntimeError(f"{tool} not found on PATH; install ffmpeg (https://www.gyan.dev/ffmpeg/builds/)")


def run(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
    """Run ffmpeg/ffprobe; raise with the tail of stderr on failure."""
    proc = subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"{args[0]} failed ({proc.returncode}):\n{proc.stderr[-2000:]}")
    return proc


def ffmpeg(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args], cwd=cwd)


def probe(path: Path) -> dict:
    out = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)])
    return json.loads(out.stdout)


def duration(path: Path) -> float:
    return float(probe(path)["format"]["duration"])


def measure_loudness(path: Path, target_lufs: float) -> dict:
    """First pass of ffmpeg's two-pass loudnorm: returns the measured_* values for the second pass."""
    proc = run(["ffmpeg", "-hide_banner", "-i", str(path),
                "-af", f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"])
    blob = proc.stderr[proc.stderr.rfind("{"):proc.stderr.rfind("}") + 1]
    return json.loads(blob)


def loudnorm_filter(m: dict, target_lufs: float) -> str:
    """Second pass: linear gain to hit the target exactly (no pumping), using first-pass measurements."""
    return (f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
            f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:"
            "linear=true")

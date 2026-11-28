"""Stage 4d: storyboard from timings, then ffmpeg render: stock clips and slow zooms, animated labels, ducked music, loudness."""
from __future__ import annotations

import json

import math
import random
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .. import media_tools
from ..config import Config
from ..media_tools import ffmpeg, loudnorm_filter, measure_loudness
from ..schemas import Script
from . import cta, parallax

MAX_SHOT_SECONDS = 5.0   # default; render.max_shot_seconds in settings.yaml (cut at least this often)
# Photo and video clips must share codec settings and timescale so concat can copy them.
CLIP_CODEC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-video_track_timescale", "15360"]


def storyboard(script: Script, timings: dict, max_shot_seconds: float = MAX_SHOT_SECONDS) -> list[dict]:
    """One or more shots per script line, each spanning part of that line's spoken time, none longer than
    `max_shot_seconds` (pass render.max_shot_seconds; produce and rescore must agree, so both read the setting)."""
    lines = script.lines()
    section_of = [s_i for s_i, sec in enumerate(script.sections) for _ in sec.lines]
    shots = []
    at = timings.get("intro")
    for i, t in enumerate(timings["lines"]):
        # A line's shot runs until the next line starts, so pauses are covered.
        end = timings["lines"][i + 1]["start"] if i + 1 < len(timings["lines"]) else timings["duration"]
        start = 0.0 if i == 0 else t["start"]
        sting = at and start <= at["start"] < end   # the intro sits between this line and the next
        span = max((at["start"] if sting else end) - start, 0.5)
        n = max(1, math.ceil(span / max_shot_seconds))
        for k in range(n):
            shots.append({"line": i, "section": section_of[i], "visual": lines[i].visual, "variant": k,
                          "label": lines[i].on_screen_text if k == 0 else "",
                          "duration": round(span / n, 3)})
        if sting:
            shots.append({"line": i, "section": section_of[i], "visual": "channel intro", "variant": 0, "label": "",
                          "duration": round(end - at["start"], 3), "intro": True})
    return shots


LABEL_IN_S, LABEL_OUT_S, LABEL_SLIDE_PX = 0.45, 0.3, 70


def _with_label(base: str, label: str | None, seconds: float) -> str:
    """Overlays the shot's label (a full-frame RGBA png, input 1): it slides in from the left with an ease-out
    while fading in, and fades out before the cut. `base` is the graph up to the background stream."""
    if not label:
        return f"{base},format=yuv420p[o]"
    fades = f"fade=t=in:st=0:d={LABEL_IN_S}:alpha=1"
    if seconds > LABEL_IN_S + LABEL_OUT_S + 0.5:
        fades += f",fade=t=out:st={seconds - LABEL_OUT_S:.3f}:d={LABEL_OUT_S}:alpha=1"
    slide = f"-{LABEL_SLIDE_PX}*pow(1-min(t/{LABEL_IN_S},1),3)"
    return f"{base}[v];[1:v]format=rgba,{fades}[l];[v][l]overlay=x='{slide}':y=0:eval=frame,format=yuv420p[o]"


def _label_input(cfg: Config, label: str | None, seconds: float) -> list[str]:
    return ["-loop", "1", "-framerate", str(cfg.settings["render"]["fps"]), "-t", f"{seconds:.3f}", "-i", label] if label else []


def _shot_clip(cfg: Config, image: str, seconds: float, out: str, zoom: tuple[float, float], label: str | None, cwd: Path) -> None:
    """A still with a slow zoom from zoom[0] to zoom[1]. The image is upscaled 4x first: zoompan crops on whole
    pixels, and at output size that rounding makes the picture shake."""
    r = cfg.settings["render"]
    w, h, frames = r["width"], r["height"], max(1, round(seconds * r["fps"]))
    z0, z1 = zoom
    base = (f"[0:v]scale={4 * w}:{4 * h}:force_original_aspect_ratio=increase,crop={4 * w}:{4 * h},"
            f"zoompan=z='{z0:.5f}+{z1 - z0:.5f}*on/{frames}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={frames}:s={w}x{h}:fps={r['fps']},setsar=1")
    ffmpeg("-i", image, *_label_input(cfg, label, seconds), "-filter_complex", _with_label(base, label, seconds),
           "-map", "[o]", "-frames:v", str(frames), *CLIP_CODEC, out, cwd=cwd)


def _parallax_clip(cfg: Config, image: str, seconds: float, out: str, zoom: tuple[float, float], label: str | None,
                   cwd: Path) -> None:
    """A still with 3D motion: frames warped by its depth map (parallax.frames), piped straight into ffmpeg,
    which adds the animated label. Sub-pixel warping, so no shake and no need to upscale first."""
    import numpy as np
    from PIL import Image
    r = cfg.settings["render"]
    w, h, frames = r["width"], r["height"], max(1, round(seconds * r["fps"]))
    with Image.open(cwd / image) as im:
        rgb = np.ascontiguousarray(np.asarray(im.convert("RGB").resize((w, h))))
    depth = parallax.cached_depth(cwd / image, cwd / "_depth")
    z0, z1 = zoom
    drift = 1 if z1 >= z0 else -1   # constant within a zoom run, so a held picture keeps one direction
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{w}x{h}", "-r", str(r["fps"]), "-i", "-", *_label_input(cfg, label, seconds),
           "-filter_complex", _with_label("[0:v]setsar=1", label, seconds), "-map", "[o]",
           "-frames:v", str(frames), *CLIP_CODEC, out]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd)
    # A stuck ffmpeg would block the frame writes (and the run lock) for ever: a watchdog stops it after
    # media_tools.TIMEOUT_S. stderr is read on its own thread so a full pipe can't stall ffmpeg either.
    timed_out = threading.Event()

    def stop() -> None:
        timed_out.set()
        proc.kill()
    watchdog = threading.Timer(media_tools.TIMEOUT_S, stop)
    err: list[bytes] = []
    reader = threading.Thread(target=lambda: err.append(proc.stderr.read()), daemon=True)
    watchdog.start()
    reader.start()
    try:
        for frame in parallax.frames(rgb, depth, z0, z1, frames, drift):
            proc.stdin.write(frame.tobytes())
    except OSError:   # ffmpeg stopped reading (finished, failed or was stopped): its exit code says which
        pass
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
    code = proc.wait()
    watchdog.cancel()
    reader.join(timeout=10)
    if timed_out.is_set():
        raise RuntimeError(f"ffmpeg did not finish {out} within {media_tools.TIMEOUT_S / 60:.0f} minutes and was stopped")
    if code != 0:
        raise RuntimeError(f"ffmpeg failed on {out}:\n{b''.join(err).decode(errors='replace')[-2000:]}")


def _video_clip(cfg: Config, clip: dict, label: str | None, seconds: float, out: str, cwd: Path, fade: float = 0.0) -> None:
    """A stock clip cut to the shot: cover-cropped, conformed to the render fps, label overlaid, no audio.
    The last frame is held if the source runs short, so every shot is exactly its planned length. `fade` > 0 dips
    the picture in from and out to black over that many seconds (the channel intro, so it doesn't jump-cut)."""
    r = cfg.settings["render"]
    w, h, frames = r["width"], r["height"], max(1, round(seconds * r["fps"]))
    bars = f"{clip['crop']}," if clip.get("crop") else ""   # black bars baked into the source
    rate = clip.get("rate", 1.0)   # below 1: a clip made to cover a longer line is played slowly
    slow = f"setpts=PTS/{rate:.4f}," if rate < 0.999 else ""
    base = (f"[0:v]{bars}{slow}scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps={r['fps']},setsar=1,"
            f"tpad=stop_mode=clone:stop_duration=5")
    if fade > 0 and seconds > 2 * fade:
        base += f",fade=t=in:st=0:d={fade:.3f},fade=t=out:st={seconds - fade:.3f}:d={fade:.3f}"
    ffmpeg("-ss", str(clip["start"]), "-i", clip["path"], *_label_input(cfg, label, seconds),
           "-filter_complex", _with_label(base, label, seconds), "-map", "[o]", "-an", "-frames:v", str(frames),
           *CLIP_CODEC, out, cwd=cwd)


def zoom_plan(shots: list[dict]) -> dict[int, tuple[float, float]]:
    """(zoom from, zoom to) for each still shot. Consecutive shots of the same still share one slow zoom,
    instead of zooming in and back out on the same picture (which reads as bouncing)."""
    plan, i, run_no = {}, 0, 0
    while i < len(shots):
        if shots[i].get("clip"):
            i += 1
            continue
        j = i
        while (j + 1 < len(shots) and not shots[j + 1].get("clip") and shots[i].get("still")
               and shots[j + 1].get("still") == shots[i]["still"]):
            j += 1
        total = sum(s["duration"] for s in shots[i:j + 1])
        span = min(0.08, 0.016 * total)   # never faster than 1.6% a second
        a, b = (1.0, 1.0 + span) if run_no % 2 == 0 else (1.0 + span, 1.0)
        t = 0.0
        for k in range(i, j + 1):
            d = shots[k]["duration"]
            plan[k] = (a + (b - a) * t / total, a + (b - a) * (t + d) / total)
            t += d
        run_no, i = run_no + 1, j + 1
    return plan


def shot_seconds(cfg: Config) -> float:
    return float(cfg.settings["render"].get("max_shot_seconds") or MAX_SHOT_SECONDS)


def _pick_music(cfg: Config) -> Path | None:
    """Any licensed track you put in assets/music/ (YouTube Audio Library, Epidemic, ...)."""
    tracks = [p for p in cfg.music_dir.glob("**/*") if p.suffix.lower() in (".mp3", ".wav", ".m4a")] if cfg.music_dir.exists() else []
    return random.choice(tracks) if tracks else None


def render(cfg: Config, shots: list[dict], out_dir: Path) -> Path:
    r = cfg.settings["render"]
    zooms = zoom_plan(shots)

    def make(i: int) -> str:
        shot, name = shots[i], f"clip_{i:03d}.mp4"
        label = f"label_{i:03d}.png" if shot["label"] and (out_dir / f"label_{i:03d}.png").exists() else None
        if shot.get("clip"):
            _video_clip(cfg, shot["clip"], label, shot["duration"], name, cwd=out_dir,
                        fade=float(r.get("intro_fade", 0.3)) if shot.get("intro") else 0.0)
        else:
            # Photos and held frames get 3D motion; title cards and graphics are flat, so a plain zoom suits them.
            three_d = r.get("parallax", True) and parallax.available() and shot.get("origin") not in ("card", "graphic")
            (_parallax_clip if three_d else _shot_clip)(cfg, f"shot_{i:03d}.jpg", shot["duration"], name, zooms[i],
                                                        label, cwd=out_dir)
        return name

    # Shots are independent ffmpeg runs, so several go at once (render.workers); order is kept for the concat.
    with ThreadPoolExecutor(max_workers=max(1, int(r.get("workers", 4)))) as pool:
        names = list(pool.map(make, range(len(shots))))
    # The call to action: a silent badge drawn over the clips it spans (render.cta), recorded for the review.
    (out_dir / "_review").mkdir(exist_ok=True)
    (out_dir / "_review" / "cta.json").write_text(json.dumps(cta.apply(cfg, shots, names, out_dir, CLIP_CODEC)), encoding="utf-8")
    (out_dir / "clips.txt").write_text("".join(f"file '{n}'\n" for n in names), encoding="utf-8")
    ffmpeg("-f", "concat", "-safe", "0", "-i", "clips.txt", "-c", "copy", "visuals.mp4", cwd=out_dir)

    # Audio first (fast, no video): mix voice and ducked music, then level it in two passes so it lands
    # on the target exactly. Single-pass loudnorm undershoots by ~2 LU on narration.
    # Gentle voice compression tames the peaks, so the linear loudness gain can reach the target.
    comp = "acompressor=threshold=-20dB:ratio=3:attack=5:release=120:makeup=4,alimiter=limit=0.8:level=false"
    music = _pick_music(cfg)
    # _review/music.json: which track went in, for the per-track licence check
    (out_dir / "_review" / "music.json").write_text(json.dumps(
        {"track": music.relative_to(cfg.music_dir).as_posix() if music else None, "gain_db": r["music_db_under_voice"]}), encoding="utf-8")
    if music:
        ffmpeg("-i", "voice.mp3", "-stream_loop", "-1", "-i", str(music), "-filter_complex",
               f"[0:a]{comp},asplit=2[vo1][vo2];[1:a]volume={r['music_db_under_voice']}dB[m];"
               f"[m][vo1]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400[duck];"
               f"[vo2][duck]amix=inputs=2:duration=first:normalize=0[a]",
               "-map", "[a]", "-ar", "48000", "mix.wav", cwd=out_dir)
    else:
        ffmpeg("-i", "voice.mp3", "-af", comp, "-ar", "48000", "mix.wav", cwd=out_dir)
    measured = measure_loudness(out_dir / "mix.wav", r["target_lufs"])

    # Level the audio on its own: run in the same graph as the video, loudnorm left multi-second holes in
    # the AAC track (the player goes silent). Captions ship as captions.srt, not burned into the picture,
    # so the video stream is copied as is.
    ffmpeg("-i", "mix.wav", "-af", loudnorm_filter(measured, r["target_lufs"]), "-ar", "48000", "level.wav", cwd=out_dir)
    ffmpeg("-i", "visuals.mp4", "-i", "level.wav", "-map", "0:v", "-map", "1:a", "-c:v", "copy",
           "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", "final.mp4", cwd=out_dir)
    # The per-shot clips and the silent timeline are only steps to final.mp4 (about 1 GB per long video).
    for f in [out_dir / "mix.wav", out_dir / "level.wav", out_dir / "visuals.mp4", out_dir / "clips.txt",
              *out_dir.glob("clip_*.mp4"), *out_dir.glob("label_*.png")]:
        f.unlink(missing_ok=True)
    return out_dir / "final.mp4"

"""Stage 5c evidence: what final.mp4 actually contains, measured, for the Virality Score and the publishing gates.

- Frames: the opening and the ending sampled separately, the whole video at a density set by its length, a frame
  after shot changes and around anything odd. These are sampled frames, never "every frame", and the report says so.
- Picture: black frames and frozen frames (start, end, length), scene changes, judged against the shot list so a
  planned fade or a held explainer graphic isn't reported as a defect.
- Sound: integrated loudness, true peak, silences, narration loudness and the music level, as measured by ffmpeg.
- Speech: final.mp4's audio transcribed (faster-whisper, if installed) and compared with the script and with
  captions.srt. Without a transcriber the narration is reported as not verified, never as verified.

Every extraction is checked (exit code, file present, readable) and runs in a fresh folder per evaluation, so a
failed step can't reuse an earlier run's files. Nothing here is estimated from the plan except where labelled.
"""
from __future__ import annotations

import difflib
import json
import math
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw

from ..config import Config
from ..media_tools import TIMEOUT_S, measure_loudness, probe
from ..schemas import Script

OPENING_MARKS = (0.5, 1.5, 3.0, 5.0, 8.0)
ENDING_MARKS = (8.0, 5.0, 3.0, 1.5, 0.3)


class EvidenceError(RuntimeError):
    """A measurement that could not be made. Callers record it; it is never turned into a pass."""


class TranscriptUnavailable(EvidenceError):
    pass


def settings(cfg: Config) -> dict:
    v = cfg.settings.get("virality") or {}
    return {"evidence": {"frames_per_minute": 4, "max_frames": 80, "opening_s": 10, "ending_s": 10, "min_frames_ok": 0.9}
            | (v.get("evidence") or {}),
            "audio": {"lufs_tolerance": 1.0, "true_peak_max": -1.0, "silence_db": -45, "silence_max_s": 1.5} | (v.get("audio") or {}),
            "transcript": {"required": True, "engine": "faster_whisper", "model": "base.en", "min_line_match": 0.8,
                           "caption_match": 0.7, "sync_tolerance_s": 0.8, "max_offset_s": 2.0, "max_flag_share": 0.03}
                          | (v.get("transcript") or {}),
            "visuals": {"black_min_s": 0.5, "freeze_min_s": 2.0, "max_static_s": 8.0, "fade_s": 1.5} | (v.get("visuals") or {})}


def _ff(args: list[str]) -> subprocess.CompletedProcess:
    """ffmpeg/ffprobe without raising: callers check the exit code and say what failed (a hang is a failure too)."""
    try:
        return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, -1, "", f"{args[0]} did not finish within {TIMEOUT_S // 60} minutes")


def fresh_dir(d: Path, tag: str) -> Path:
    """A new, empty evidence folder for this evaluation; earlier evaluations' folders are removed."""
    root = d / "_review" / "evidence"
    if root.exists():
        for old in root.iterdir():
            shutil.rmtree(old, ignore_errors=True) if old.is_dir() else old.unlink(missing_ok=True)
    out = root / f"{tag}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')}"
    out.mkdir(parents=True)
    return out


def _mmss(t: float) -> str:
    return f"{int(t) // 60}:{int(t) % 60:02d}"


# ---------------------------------------------------------------- frames

def sample_times(duration: float, shot_starts: list[float], cfg: Config, anomalies: list[float] = ()) -> list[tuple[float, str]]:
    """(seconds, why) for every frame to grab: opening, ending, an even spread, transitions and anomalies, in time
    order, without duplicates (0.25 s apart at least) and never past the end. Safe for very short videos."""
    e = settings(cfg)["evidence"]
    if not duration or not math.isfinite(duration) or duration <= 0:
        return []
    last = max(0.0, duration - 0.05)
    picks: list[tuple[float, str]] = []
    picks += [(t, "opening") for t in OPENING_MARKS if t <= min(e["opening_s"], last)]
    picks += [(duration - t, "ending") for t in ENDING_MARKS if t <= e["ending_s"] and duration - t >= 0]
    picks += [(t + 0.2, "anomaly") for t in anomalies]
    body_from, body_to = min(e["opening_s"], duration / 3), max(duration - e["ending_s"], duration * 2 / 3)
    n = max(3, int(duration / 60 * e["frames_per_minute"]))
    picks += [(body_from + (k + 0.5) * (body_to - body_from) / n, "body") for k in range(n)]
    room = max(0, e["max_frames"] - len(picks))
    cuts = [t + 0.4 for t in shot_starts[1:]]
    if cuts and room:
        picks += [(t, "transition") for t in cuts[::max(1, math.ceil(len(cuts) / max(1, room // 2)))]]
    rank = {"opening": 0, "ending": 0, "anomaly": 1, "body": 2, "transition": 3}
    chosen: list[tuple[float, str]] = []
    for t, why in sorted(((min(max(0.0, t), last), why) for t, why in picks), key=lambda p: (rank[p[1]], p[0])):
        if len(chosen) >= e["max_frames"]:
            break
        if all(abs(t - c) >= 0.25 for c, _ in chosen):
            chosen.append((round(t, 2), why))
    return sorted(chosen)


def grab_frames(video: Path, times: list[tuple[float, str]], out: Path, width: int = 330) -> tuple[list[dict], list[str]]:
    """Extract each frame into `out` and check it: exit code, file written, image readable."""
    frames, errors = [], []
    for n, (t, why) in enumerate(times):
        path = out / f"frame_{n:03d}.jpg"
        proc = _ff(["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
                    "-vf", f"scale={width}:-2", str(path)])
        try:
            if proc.returncode != 0 or not path.exists() or path.stat().st_size == 0:
                raise EvidenceError((proc.stderr or "no frame written").strip()[-200:])
            with Image.open(path) as img:
                img.verify()
            frames.append({"t": t, "why": why, "path": path})
        except Exception as e:
            errors.append(f"frame at {_mmss(t)} ({why}): {type(e).__name__}: {e}")
    return frames, errors


def planned_frames(d: Path, shots: list[dict], times: list[tuple[float, str]], out: Path) -> tuple[list[dict], list[str]]:
    """Before the render: the planned shot picture at each time (no labels, no motion)."""
    ends, t = [], 0.0
    for s in shots:
        t += s["duration"]
        ends.append(t)
    frames, errors = [], []
    for n, (at, why) in enumerate(times):
        k = next((i for i, e in enumerate(ends) if at < e), len(shots) - 1)
        src, dst = d / f"shot_{k:03d}.jpg", out / f"frame_{n:03d}.jpg"
        if src.exists():
            shutil.copyfile(src, dst)
            frames.append({"t": at, "why": why, "path": dst})
        else:
            errors.append(f"planned shot {k} has no picture ({src.name})")
    return frames, errors


def contact_sheets(frames: list[dict], out: Path, per_sheet: int = 36, cols: int = 9) -> list[Path]:
    """Opening and ending on the first sheet, the rest after; each frame stamped with its time and why it was taken."""
    from . import assets
    tw, th = 330, 186
    first = [f for f in frames if f["why"] in ("opening", "ending")]
    rest = [f for f in frames if f not in first]
    groups = [first] + [rest[k:k + per_sheet] for k in range(0, len(rest), per_sheet)] if first else \
        [rest[k:k + per_sheet] for k in range(0, len(rest), per_sheet)]
    sheets = []
    for g, group in enumerate(x for x in groups if x):
        rows = math.ceil(len(group) / cols)
        sheet = Image.new("RGB", (tw * cols, th * rows), (16, 16, 18))
        draw = ImageDraw.Draw(sheet)
        for n, f in enumerate(group):
            x, y = (n % cols) * tw, (n // cols) * th
            sheet.paste(assets.load_image(f["path"]).convert("RGB").resize((tw, th)), (x, y))
            draw.rectangle([x, y, x + 120, y + 16], fill=(0, 0, 0))
            draw.text((x + 4, y + 3), f"{_mmss(f['t'])} {f['why']}", fill=(255, 255, 255))
        path = out / f"sheet_{g:02d}.jpg"
        sheet.save(path, quality=85)
        sheets.append(path)
    return sheets


# ---------------------------------------------------------------- picture: black, frozen, scene changes

def scan_video(video: Path, cfg: Config) -> dict:
    """One decoding pass (scaled down) for black frames, frozen frames and scene changes."""
    v = settings(cfg)["visuals"]
    vf = (f"scale=320:-2,blackdetect=d={v['black_min_s']}:pix_th=0.08,freezedetect=n=-60dB:d={v['freeze_min_s']},"
          "select='gt(scene\\,0.4)',showinfo")
    proc = _ff(["ffmpeg", "-hide_banner", "-i", str(video), "-vf", vf, "-an", "-f", "null", "-"])
    if proc.returncode != 0:
        raise EvidenceError(f"picture scan failed: {proc.stderr.strip()[-300:]}")
    err = proc.stderr
    black = [{"start": float(a), "end": float(b), "duration": float(c)}
             for a, b, c in re.findall(r"black_start:([\d.]+) black_end:([\d.]+) black_duration:([\d.]+)", err)]
    # In order, so a start whose end ffmpeg never logs can't shift every later pair (it happens when the filter graph
    # is reconfigured mid-stream). A start with no end of its own is dropped rather than guessed.
    freeze, open_at = [], None
    for kind, val in re.findall(r"freeze_(start|duration|end): ([\d.]+)", err):
        val = float(val)
        if kind == "start":
            open_at = val
        elif kind == "duration" and open_at is not None:
            freeze.append({"start": open_at, "end": open_at + val, "duration": val})
        elif kind == "end" and open_at is not None and not (freeze and freeze[-1]["start"] == open_at):
            freeze.append({"start": open_at, "end": val, "duration": val - open_at})
    scenes = [float(x) for x in re.findall(r"pts_time:([\d.]+)", err)]
    return {"black": black, "freeze": freeze, "scenes": scenes}


def _starts(shots: list[dict]) -> list[float]:
    t, out = 0.0, []
    for s in shots:
        out.append(t)
        t += s["duration"]
    return out


def shot_at(shots: list[dict], t: float) -> int:
    acc = 0.0
    for i, s in enumerate(shots):
        acc += s["duration"]
        if t < acc:
            return i
    return max(0, len(shots) - 1)


def classify_picture(scan: dict, shots: list[dict], duration: float, cfg: Config) -> dict:
    """Black frames at the very start or end are the planned fade; others are defects. A freeze on a moving clip, or
    one longer than max_static_s, is a defect; a held explainer graphic or photo within that limit is intended."""
    v = settings(cfg)["visuals"]
    sting = next(((t, t + s["duration"]) for t, s in zip(_starts(shots), shots) if s.get("intro")), None)   # the planned channel intro
    black = [b | {"intended": b["start"] < v["fade_s"] or b["end"] > duration - v["fade_s"]
                  or bool(sting and b["start"] >= sting[0] - 0.2 and b["end"] <= sting[1] + 0.2)} for b in scan["black"]]
    freeze = []
    for f in scan["freeze"]:
        k = shot_at(shots, f["start"]) if shots else None
        moving = k is not None and "clip" in shots[k] and shots[k].get("origin") != "graphic"
        intended = not moving and f["duration"] <= v["max_static_s"]
        freeze.append(f | {"shot": k, "intended": intended,
                           "why": "held still within the limit" if intended else
                           ("a moving clip froze" if moving else f"held for {f['duration']:.1f} s, over {v['max_static_s']} s")})
    return {"black": black, "freeze": freeze, "scenes": scan["scenes"],
            "unexpected_black": [b for b in black if not b["intended"]], "unexpected_freeze": [f for f in freeze if not f["intended"]]}


# ---------------------------------------------------------------- sound

def audio_measure(video: Path, cfg: Config, d: Path, timings: dict) -> dict:
    """Measured loudness, true peak and silences of final.mp4, the narration's loudness from voice.mp3 and the music
    track's level. Gaps are silences over silence_max_s that aren't a planned pause."""
    a = settings(cfg)["audio"]
    target = cfg.settings["render"]["target_lufs"]
    proc = _ff(["ffmpeg", "-hide_banner", "-nostats", "-i", str(video), "-map", "0:a:0", "-af", "ebur128=peak=true",
                "-f", "null", "-"])
    if proc.returncode != 0:
        raise EvidenceError(f"loudness measurement failed (no audio stream?): {proc.stderr.strip()[-300:]}")
    summary = proc.stderr[proc.stderr.rfind("Summary:"):]
    lufs = re.search(r"I:\s+(-?[\d.]+) LUFS", summary)
    peak = re.search(r"True peak:\s+Peak:\s+(-?[\d.]+|-inf) dBFS", summary, re.S)
    if not lufs:
        raise EvidenceError("loudness measurement printed no integrated loudness")
    sil = _ff(["ffmpeg", "-hide_banner", "-i", str(video), "-map", "0:a:0",
               "-af", f"silencedetect=noise={a['silence_db']}dB:d={a['silence_max_s']}", "-f", "null", "-"])
    if sil.returncode != 0:
        raise EvidenceError(f"silence detection failed: {sil.stderr.strip()[-300:]}")
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", sil.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", sil.stderr)]
    silences = [{"start": max(0.0, s), "end": ends[i] if i < len(ends) else None} for i, s in enumerate(starts)]
    planned = [l["end"] for l in timings.get("lines", [])]
    intro = timings.get("intro") or {}
    gaps = [s for s in silences if s["end"] is not None and not any(abs(s["start"] - p) <= 0.6 for p in planned)
            and not (intro and abs(s["start"] - intro.get("start", -9)) <= 1.0)]
    info = probe(video)
    astream = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    out = {"integrated_lufs": float(lufs.group(1)), "target_lufs": target,
           "true_peak_dbtp": None if not peak or peak.group(1) == "-inf" else float(peak.group(1)),
           "silences": silences, "gaps": gaps, "audio_seconds": float(astream.get("duration", 0) or 0) if astream else 0.0,
           "video_seconds": float(info["format"].get("duration", 0) or 0)}
    voice = d / "voice.mp3"
    out["narration_lufs"] = float(measure_loudness(voice, target)["input_i"]) if voice.exists() else None
    music = json.loads((d / "_review" / "music.json").read_text(encoding="utf-8")) if (d / "_review" / "music.json").exists() else {}
    if music.get("track") and (cfg.music_dir / music["track"]).exists():
        level = float(measure_loudness(cfg.music_dir / music["track"], target)["input_i"]) + float(music.get("gain_db", 0))
        out["music_lufs_estimate"] = round(level, 1)   # the track's loudness plus the mix gain, before ducking
        out["narration_over_music_db"] = round(out["narration_lufs"] - level, 1) if out["narration_lufs"] is not None else None
    else:
        out["music_lufs_estimate"] = None
        out["narration_over_music_db"] = None
    out["problems"] = ([f"loudness {out['integrated_lufs']:.1f} LUFS is not within {a['lufs_tolerance']} of {target}"]
                       if abs(out["integrated_lufs"] - target) > a["lufs_tolerance"] else [])
    if out["true_peak_dbtp"] is not None and out["true_peak_dbtp"] > a["true_peak_max"]:
        out["problems"].append(f"true peak {out['true_peak_dbtp']:.1f} dBTP is over {a['true_peak_max']} (clipping risk)")
    out["problems"] += [f"unplanned silence {_mmss(g['start'])}-{_mmss(g['end'])} ({g['end'] - g['start']:.1f} s)" for g in gaps]
    if out["audio_seconds"] and out["video_seconds"] and out["audio_seconds"] < out["video_seconds"] - 0.5:
        out["problems"].append(f"audio stream {out['audio_seconds']:.1f} s is shorter than the video {out['video_seconds']:.1f} s")
    if out["narration_over_music_db"] is not None and out["narration_over_music_db"] < 10:
        out["problems"].append(f"music only {out['narration_over_music_db']:.0f} dB under the narration (estimate)")
    return out


# ---------------------------------------------------------------- speech: transcript vs script vs captions

def transcribe(video: Path, cfg: Config) -> list[dict]:
    """[{"w", "start", "end"}] heard in final.mp4. Raises TranscriptUnavailable when no recogniser is installed."""
    t = settings(cfg)["transcript"]
    if t["engine"] != "faster_whisper":
        raise TranscriptUnavailable(f"unknown transcript engine {t['engine']!r}")
    try:
        from faster_whisper import WhisperModel   # optional: pip install faster-whisper
    except ImportError as e:
        raise TranscriptUnavailable("speech recognition is not installed (pip install faster-whisper)") from e
    # Decode with ffmpeg (16 kHz mono float) rather than faster-whisper's own PyAV decoder, which breaks across
    # PyAV releases; checked like every other extraction.
    try:
        proc = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-map", "0:a:0", "-ac", "1", "-ar", "16000",
                               "-f", "f32le", "-"], capture_output=True, timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired as e:
        raise EvidenceError(f"audio for transcription was not decoded within {TIMEOUT_S // 60} minutes") from e
    if proc.returncode != 0 or not proc.stdout:
        raise EvidenceError(f"audio for transcription could not be decoded: {proc.stderr.decode(errors='replace')[-200:]}")
    try:
        import numpy as np
        model = WhisperModel(t["model"], device="cpu", compute_type="int8")
        segments, _ = model.transcribe(np.frombuffer(proc.stdout, dtype=np.float32), language="en", word_timestamps=True,
                                       vad_filter=False)
        return [{"w": w.word.strip(), "start": float(w.start), "end": float(w.end)} for seg in segments for w in (seg.words or [])]
    except Exception as e:
        raise EvidenceError(f"transcription failed: {type(e).__name__}: {e}") from e


ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


SAME = {"tonnes": "tons", "tonne": "ton", "grey": "gray", "programme": "program", "aluminium": "aluminum"}


def _say(n: int) -> list[str]:
    """An integer in words, as a speech recogniser and a TTS voice both meet it ("2,000" = "two thousand")."""
    if n < 20:
        return [ONES[n]]
    if n < 100:
        return [TENS[n // 10]] + ([ONES[n % 10]] if n % 10 else [])
    for size, name in ((10 ** 9, "billion"), (10 ** 6, "million"), (1000, "thousand"), (100, "hundred")):
        if n >= size:
            return _say(n // size) + [name] + (_say(n % size) if n % size else [])
    return []


def _canon(word: str) -> list[str]:
    """One token in a form both sides share: numbers spelled out, British and American spellings merged."""
    w = SAME.get(word, word).replace(",", "")
    if re.fullmatch(r"\d+(\.\d+)?", w):
        whole, _, frac = w.partition(".")
        out = _say(int(whole)) if len(whole) <= 12 else [whole]
        return out + (["point", *[ONES[int(c)] for c in frac]] if frac else [])
    for a, b in (("ours", "ors"), ("our", "or"), ("tres", "ters"), ("tre", "ter"), ("ised", "ized"), ("ising", "izing"),
                 ("ise", "ize"), ("ogue", "og")):
        if w.endswith(a) and len(w) >= len(a) + 2:
            return [w[: -len(a)] + b]
    return [w]


def _norm(text: str) -> list[str]:
    raw = re.findall(r"[a-z0-9']+(?:[.,]\d+)*", text.lower().replace("’", "'").replace("%", " percent"))
    return [t for w in raw for t in _canon(w.strip("'")) if t]


def _tokens(words: list[dict]) -> list[tuple[str, float]]:
    """The transcript as normalized tokens, each with the time of the word it came from."""
    return [(t, w["start"]) for w in words for t in _norm(w["w"])]


def _alike(a: str, b: str) -> bool:
    return a == b or (min(len(a), len(b)) >= 3 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.72)


def _as_heard(want: list[str], heard: list[str]) -> list[str]:
    """The heard words, with near-misses of expected words read as those words. A recogniser spells names and
    compounds its own way ("kor tussem" for Kortessem, "useware" for use-wear, "nowhere" for "no wear"), and video
    #10 failed its technical gate on 22 such captions and one 'missing' line that were all spoken correctly. Only
    words from the expected text can be matched, so speech that isn't there still isn't heard."""
    pairs = {a + b: [a, b] for a, b in zip(want, want[1:])}
    out, i = [], 0
    while i < len(heard):
        h, joined = heard[i], heard[i] + heard[i + 1] if i + 1 < len(heard) else ""
        if h in want or h in pairs:
            out += pairs.get(h, [h]) if h not in want else [h]
        elif joined and (w := next((w for w in want if _alike(joined, w)), None)) and not any(_alike(h, x) for x in want):
            out.append(w)
            i += 1
        elif (two := next((p for p in pairs if _alike(h, p)), None)):
            out += pairs[two]
        else:
            out.append(next((w for w in want if _alike(h, w)), h))
        i += 1
    return out


def _covered(want: list[str], heard: list[str]) -> float:
    """Share of the expected words that were heard, in order (extra heard words don't count against it)."""
    if not want:
        return 1.0
    sm = difflib.SequenceMatcher(None, want, _as_heard(want, heard), autojunk=False)
    return sum(b.size for b in sm.get_matching_blocks()) / len(want)


def _onset(want: list[str], toks: list[tuple[str, float]], near: float, reach: float = 2.0) -> float | None:
    """When the first words of `want` were spoken, looking within `reach` seconds of `near` (closest match wins)."""
    head = want[:2]
    if not head:
        return None
    hits = [toks[i][1] for i in range(len(toks) - len(head) + 1)
            if abs(toks[i][1] - near) <= reach and [t for t, _ in toks[i:i + len(head)]] == head]
    return min(hits, key=lambda x: abs(x - near)) if hits else None


def compare_narration(cfg: Config, script: Script, timings: dict, words: list[dict]) -> dict:
    """Each script line against what was heard in its time window: the share of its words heard, and when it started.
    Below min_line_match is reported as uncertain (the recogniser may have misheard), below half of it as missing."""
    t = settings(cfg)["transcript"]
    toks = _tokens(words)
    rows, lines = [], script.lines()
    for meta, line in zip(timings.get("lines", []), lines):
        expected = _norm(line.narration)
        heard = [x for x, at in toks if meta["start"] - 0.8 <= at <= meta["end"] + 0.8]
        cover = _covered(expected, heard)
        first = _onset(expected, toks, meta["start"])
        drift = None if first is None else round(first - meta["start"], 2)
        status = "ok" if cover >= t["min_line_match"] else ("uncertain" if cover >= t["min_line_match"] / 2 else "missing")
        if status == "ok" and drift is not None and abs(drift) > t["sync_tolerance_s"]:
            status = "late" if drift > 0 else "early"
        rows.append({"line": meta["index"], "start": meta["start"], "match": round(cover, 2), "drift_s": drift, "status": status})
    heard_all = [x for x, _ in toks]
    grams = [tuple(heard_all[i:i + 5]) for i in range(len(heard_all) - 4)]
    script_text = " ".join(_norm(script.narration()))
    repeated = sorted({" ".join(g) for i, g in enumerate(grams) if g in grams[i + 5:i + 40] and script_text.count(" ".join(g)) < 2})
    windows = [(m["start"] - 0.8, m["end"] + 0.8) for m in timings.get("lines", [])]
    stray = [w for w in words if not any(a <= w["start"] <= b for a, b in windows)]
    return {"lines": rows, "missing": [r for r in rows if r["status"] == "missing"],
            "uncertain": [r for r in rows if r["status"] == "uncertain"],
            "timing": [r for r in rows if r["status"] in ("late", "early")], "repeated": repeated[:10],
            "unexpected": " ".join(w["w"] for w in stray)[:300] if len(stray) >= 3 else ""}


def _srt(path: Path) -> list[dict]:
    def secs(ts: str) -> float:
        h, m, s = ts.replace(",", ".").split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)
    cues = []
    for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8").strip()):
        rows = block.strip().splitlines()
        m = re.match(r"(\S+) --> (\S+)", rows[1]) if len(rows) >= 3 else None
        if m:
            cues.append({"start": secs(m[1]), "end": secs(m[2]), "text": " ".join(rows[2:])})
    return cues


def compare_captions(cfg: Config, srt: Path, words: list[dict]) -> dict:
    """captions.srt against the speech: the share of each cue's words spoken in its window, the cue's start against
    when its first words were actually said, and speech no cue covers."""
    t = settings(cfg)["transcript"]
    if not srt.exists():
        return {"cues": 0, "mismatched": [], "out_of_sync": [], "uncovered": [], "problems": ["captions.srt is missing"]}
    cues, toks = _srt(srt), _tokens(words)
    mismatched, late = [], []
    for c in cues:
        want = _norm(c["text"])
        heard = [x for x, at in toks if c["start"] - t["sync_tolerance_s"] <= at <= c["end"] + t["sync_tolerance_s"]]
        cover = _covered(want, heard)
        if cover < t["caption_match"]:
            mismatched.append({"start": c["start"], "text": c["text"][:80], "match": round(cover, 2)})
        first = _onset(want, toks, c["start"])
        if first is not None and abs(first - c["start"]) > t["sync_tolerance_s"]:
            late.append({"start": c["start"], "text": c["text"][:60], "offset_s": round(first - c["start"], 2)})
    uncovered = [w for w in words if not any(c["start"] - 0.3 <= w["start"] <= c["end"] + 0.3 for c in cues)]
    problems = ([f"{len(mismatched)} caption(s) don't match the speech"] if mismatched else []) \
        + ([f"{len(late)} caption(s) more than {t['sync_tolerance_s']} s off the speech"] if late else []) \
        + ([f"{len(uncovered)} spoken word(s) have no caption"] if len(uncovered) >= 3 else [])
    return {"cues": len(cues), "words": len(words), "mismatched_n": len(mismatched), "out_of_sync_n": len(late),
            "worst_offset_s": max((abs(x["offset_s"]) for x in late), default=0.0), "uncovered_n": len(uncovered),
            "mismatched": mismatched[:20], "out_of_sync": late[:20],
            "uncovered": [f"{_mmss(w['start'])} {w['w']}" for w in uncovered[:20]], "problems": problems}


# ---------------------------------------------------------------- everything, for one evaluation

def collect(cfg: Config, d: Path, script: Script, timings: dict, shots: list[dict], rendered: bool) -> dict:
    """All evidence for one evaluation. `errors` lists measurements that failed; `not_measured` what could not be
    measured at this stage. Neither is ever reported as passed."""
    out_dir = fresh_dir(d, "render" if rendered else "planned")
    starts, t = [], 0.0
    for s in shots:
        starts.append(t)
        t += s["duration"]
    ev: dict = {"dir": str(out_dir), "rendered": rendered, "errors": [], "not_measured": []}
    final = d / "final.mp4"
    if rendered:
        if not final.exists():
            ev["errors"].append("final.mp4 is missing")
            return ev | {"frames": [], "sheets": [], "frames_ok": 0.0}
        try:
            duration = float(probe(final)["format"]["duration"])
        except Exception as e:
            ev["errors"].append(f"final.mp4 can't be read: {e}")
            return ev | {"frames": [], "sheets": [], "frames_ok": 0.0}
        try:
            picture = classify_picture(scan_video(final, cfg), shots, duration, cfg)
        except EvidenceError as e:
            ev["errors"].append(str(e))
            picture = None
        anomalies = [x["start"] for x in (picture["unexpected_black"] + picture["unexpected_freeze"])] if picture else []
        times = sample_times(duration, starts, cfg, anomalies)
        frames, errs = grab_frames(final, times, out_dir)
        try:
            audio = audio_measure(final, cfg, d, timings)
        except EvidenceError as e:
            ev["errors"].append(str(e))
            audio = None
        speech = captions = None
        try:
            words = transcribe(final, cfg)
            speech = compare_narration(cfg, script, timings, words)
            captions = compare_captions(cfg, d / "captions.srt", words)
        except TranscriptUnavailable as e:
            ev["not_measured"].append(f"narration and captions against the audio: {e}")
        except EvidenceError as e:
            ev["errors"].append(str(e))
        ev |= {"duration": duration, "picture": picture, "audio": audio, "speech": speech, "captions": captions}
    else:
        duration = t
        times = sample_times(duration, starts, cfg)
        frames, errs = planned_frames(d, shots, times, out_dir)
        ev["not_measured"].append("picture, sound, speech and captions: measured after the render")
        ev |= {"duration": duration, "picture": None, "audio": None, "speech": None, "captions": None}
    ok = len(frames) / len(times) if times else 0.0
    if times and ok < settings(cfg)["evidence"]["min_frames_ok"]:
        ev["errors"].append(f"only {len(frames)} of {len(times)} frames could be extracted")
    for part in ("opening", "ending"):
        if not any(f["why"] == part for f in frames):
            ev["errors"].append(f"no {part} frame could be extracted")
    ev["errors"] += errs[:10]
    ev |= {"frames": [{"t": f["t"], "why": f["why"], "path": str(f["path"])} for f in frames], "frames_ok": round(ok, 3),
           "frames_asked": len(times), "sheets": [str(p) for p in contact_sheets(frames, out_dir)] if frames else []}
    return ev


def summary(ev: dict) -> dict:
    """The parts of the evidence worth storing in the database and the report (no file paths)."""
    keep = {k: ev.get(k) for k in ("rendered", "duration", "errors", "not_measured", "frames_ok", "frames_asked", "audio",
                                    "speech", "captions")}
    pic = ev.get("picture")
    keep["picture"] = {k: pic[k] for k in ("black", "freeze", "unexpected_black", "unexpected_freeze")} | {"scene_changes": len(pic["scenes"])} \
        if pic else None
    keep["frames"] = [{"t": f["t"], "why": f["why"]} for f in ev.get("frames", [])]
    return keep

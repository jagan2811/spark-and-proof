"""Stage 4a: voiceover with word timings. Timings drive captions, scene cuts and chapters."""
from __future__ import annotations

import base64
import wave
from functools import lru_cache
from pathlib import Path

import requests

from ..config import ROOT, Config, env
from ..media_tools import duration, ffmpeg
from .script import spoken
from ..schemas import Script, ScriptLine
from . import intro


def synthesize(cfg: Config, script: Script, out_dir: Path) -> dict:
    """Writes voice.mp3 and returns {"duration", "words": [...], "lines": [...]}.

    One TTS request per section (keeps each request well under provider text limits);
    the section files are concatenated and their timings offset.
    """
    provider = "dummy" if cfg.dry_run else cfg.settings["voice"]["provider"]
    words: list[dict] = []
    lines: list[dict] = []
    parts: list[Path] = []
    offset = 0.0
    line_index = 0
    intro_at = None
    for s_i, section in enumerate(script.sections):
        text = " ".join(l.narration for l in section.lines)
        part = out_dir / f"voice_{s_i:02d}.mp3"
        if provider == "elevenlabs":
            section_words = _elevenlabs(cfg, text, part)
        elif provider == "kokoro":
            section_words = _kokoro(cfg, section.lines, part, script.pronunciations)
        else:
            section_words = _dummy(cfg, text, part)
        part_len = duration(part)

        # Map words back to script lines by word count.
        cursor = 0
        for line in section.lines:
            n = len(line.narration.split())
            chunk = section_words[cursor:cursor + n] or section_words[-1:]
            lines.append({"index": line_index, "section": s_i,
                          "start": round(offset + chunk[0]["start"], 3), "end": round(offset + chunk[-1]["end"], 3)})
            cursor += n
            line_index += 1
        words += [{**w, "start": round(offset + w["start"], 3), "end": round(offset + w["end"], 3)} for w in section_words]
        parts.append(part)
        offset += part_len
        if s_i == 0 and not cfg.dry_run:   # the channel intro plays after the Spark, with its own sound
            sting = out_dir / "voice_intro.mp3"
            intro.audio(cfg, part, sting)
            intro_at = {"start": round(offset, 3), "seconds": round(duration(sting), 3)}
            parts.append(sting)
            offset += intro_at["seconds"]

    concat = out_dir / "voice_parts.txt"
    concat.write_text("".join(f"file '{p.name}'\n" for p in parts), encoding="utf-8")
    ffmpeg("-f", "concat", "-safe", "0", "-i", concat.name, "-c:a", "libmp3lame", "-b:a", "192k", "voice.mp3", cwd=out_dir)
    return {"duration": round(duration(out_dir / "voice.mp3"), 3), "words": words, "lines": lines,
            **({"intro": intro_at} if intro_at else {})}


def _elevenlabs(cfg: Config, text: str, out: Path) -> list[dict]:
    voice_id = env("ELEVENLABS_VOICE_ID", required=True)
    r = requests.post(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps",
        headers={"xi-api-key": env("ELEVENLABS_API_KEY", required=True)},
        json={"text": text, "model_id": cfg.settings["voice"]["model_id"]},
        timeout=300,
    )
    r.raise_for_status()
    data = r.json()
    out.write_bytes(base64.b64decode(data["audio_base64"]))
    a = data["alignment"]
    return _chars_to_words(a["characters"], a["character_start_times_seconds"], a["character_end_times_seconds"])


def _chars_to_words(chars: list[str], starts: list[float], ends: list[float]) -> list[dict]:
    words, current, w_start, w_end = [], "", 0.0, 0.0
    for ch, st, en in zip(chars, starts, ends):
        if ch.isspace():
            if current:
                words.append({"w": current, "start": w_start, "end": w_end})
                current = ""
            continue
        if not current:
            w_start = st
        current += ch
        w_end = en
    if current:
        words.append({"w": current, "start": w_start, "end": w_end})
    return words


KOKORO_DIR = ROOT / "models" / "kokoro"
KOKORO_FILES = {
    "kokoro-v1.0.onnx": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx",
    "voices-v1.0.bin": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin",
}
SECTION_GAP_S = 0.6        # at least this much silence where one section hands over to the next
PACE_SPEED = {"slow": 0.9, "normal": 1.0, "fast": 1.07}   # times voice.kokoro_speed; Kokoro has no emphasis control,
                                                          # so pace, pauses and punctuation carry the delivery


@lru_cache(maxsize=1)
def _kokoro_model():
    missing = [f for f in KOKORO_FILES if not (KOKORO_DIR / f).exists()]
    if missing:
        raise RuntimeError(f"Kokoro model files missing in {KOKORO_DIR}: {', '.join(missing)}. "
                           "Download them from " + ", ".join(KOKORO_FILES[f] for f in missing))
    from kokoro_onnx import Kokoro
    return Kokoro(str(KOKORO_DIR / "kokoro-v1.0.onnx"), str(KOKORO_DIR / "voices-v1.0.bin"))


def _spread_words(text: str, start: float, end: float) -> list[dict]:
    """Word timings inside one line, proportional to word length (+ a little for punctuation pauses)."""
    tokens = text.split()
    weights = [len(t) + 2 + (3 if t[-1] in ",;:" else 5 if t[-1] in ".?!" else 0) for t in tokens]
    total, t, words = sum(weights) or 1, start, []
    for tok, w in zip(tokens, weights):
        d = (end - start) * w / total
        words.append({"w": tok, "start": round(t, 3), "end": round(t + d * 0.92, 3)})
        t += d
    return words


def _kokoro(cfg: Config, lines: list[ScriptLine], out: Path, pronunciations=()) -> list[dict]:
    """Local, free TTS. One synthesis per script line, so line boundaries are exact and each line gets its own
    pace and the pause the script asks for; word timings inside a line are spread proportionally."""
    import numpy as np

    v = cfg.settings["voice"]
    model = _kokoro_model()
    chunks, words, t = [], [], 0.0
    sr = 24000
    for i, line in enumerate(lines):
        speed = v.get("kokoro_speed", 1.0) * PACE_SPEED.get(line.pace, 1.0)
        # The voice says the respelling of hard names; captions and timings keep the written words.
        audio, sr = model.create(spoken(line.narration, pronunciations), voice=v["kokoro_voice"], speed=speed, lang="en-us")
        dur = len(audio) / sr
        words += _spread_words(line.narration, t, t + dur)
        chunks.append(audio)
        t += dur
        gap = min(max(line.pause_after, 0.12), 1.6)
        if i == len(lines) - 1:
            gap = max(gap, SECTION_GAP_S)
        chunks.append(np.zeros(int(gap * sr), dtype=np.float32))
        t += gap
    pcm = (np.clip(np.concatenate(chunks), -1, 1) * 32767).astype("<i2")
    wav = out.with_suffix(".wav")
    with wave.open(str(wav), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sr)
        f.writeframes(pcm.tobytes())
    ffmpeg("-i", str(wav), "-c:a", "libmp3lame", "-b:a", "192k", str(out))
    wav.unlink()
    return words


def _dummy(cfg: Config, text: str, out: Path) -> list[dict]:
    """Dry run: a quiet tone of the right length, with words spaced at the target speaking rate."""
    per_word = 60 / cfg.niche["format"]["words_per_minute"]
    tokens = text.split()
    total = max(1.0, len(tokens) * per_word)
    ffmpeg("-f", "lavfi", "-i", f"sine=frequency=220:duration={total:.2f}", "-af", "volume=0.3",
           "-c:a", "libmp3lame", "-b:a", "128k", str(out))
    return [{"w": t, "start": i * per_word, "end": (i + 1) * per_word - 0.05} for i, t in enumerate(tokens)]

"""The channel intro: a short title sting that plays right after the Spark, so the hook still comes first.
assets/intro.mp4 is built once, over assets/intro_flow.mp4 if that exists, else over the channel's navy."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from ..config import ROOT, Config
from ..media_tools import duration, ffmpeg, probe
from .assets import ACCENT, LABEL_FONT

SECONDS = 4.0


def _title(cfg: Config, w: int, h: int, out: Path) -> None:
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for text, size, fill, y in ((cfg.niche["channel_name"], h // 8, (255, 255, 255, 255), 0.42),
                                (cfg.niche["tagline"], h // 26, (*ACCENT, 255), 0.6)):
        f = ImageFont.truetype(str(LABEL_FONT), size)
        d.text(((w - d.textlength(text, font=f)) / 2, h * y), text, font=f, fill=fill)
    img.save(out)


def ensure(cfg: Config) -> Path:
    """assets/intro.mp4, building it on first use. It carries a soft chime, so the gap isn't dead air."""
    out = ROOT / "assets" / "intro.mp4"
    if out.exists():
        return out
    r = cfg.settings["render"]
    w, h, fps = r["width"], r["height"], r["fps"]
    flow = ROOT / "assets" / "intro_flow.mp4"
    title = ROOT / "assets" / "_intro_title.png"
    _title(cfg, w, h, title)
    picture = ["-t", str(SECONDS), "-i", str(flow)] if flow.exists() else \
        ["-f", "lavfi", "-i", f"color=c=0x0B1626:s={w}x{h}:r={fps}:d={SECONDS}"]
    ffmpeg(*picture, "-loop", "1", "-t", str(SECONDS), "-i", str(title),
           "-f", "lavfi", "-i", f"sine=frequency=392:duration={SECONDS}",
           "-f", "lavfi", "-i", f"sine=frequency=587:duration={SECONDS}",
           "-filter_complex",
           f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps={fps},setsar=1[b];"
           f"[1:v]format=rgba,fade=t=in:st=0.5:d=0.8:alpha=1[t];[b][t]overlay=format=auto,format=yuv420p[v];"
           f"[2:a][3:a]amix=inputs=2,volume=0.6,afade=t=in:d=0.3,afade=t=out:st={SECONDS - 0.8}:d=0.8[a]",
           "-map", "[v]", "-map", "[a]", "-t", str(SECONDS), "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p",
           "-c:a", "aac", str(out))
    title.unlink()
    return out


def audio(cfg: Config, like: Path, out: Path) -> None:
    """The intro's sound as a voice part: same format as `like`, so the parts join cleanly. A short fade at each
    end, so a supplied intro with sound from its first frame doesn't click in after the Spark or cut off sharply."""
    a = next(s for s in probe(like)["streams"] if s["codec_type"] == "audio")
    clip = ensure(cfg)
    fade_out = max(0.0, duration(clip) - 0.4)
    ffmpeg("-i", str(clip), "-vn", "-af", f"afade=t=in:d=0.1,afade=t=out:st={fade_out:.3f}:d=0.4",
           "-ar", str(a["sample_rate"]), "-ac", str(a["channels"]), "-c:a", "libmp3lame", str(out))

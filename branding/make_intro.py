"""Build assets/intro.mp4 from a Google Flow clip of the logo animation (a golden sparkle, then a white checkmark drawn
up to it, on a navy starfield, as in the intro prompt). Once the drawing has settled, "Spark and Proof" and the tagline
fade in to its right, as in the banner (make_branding's fonts and colours). The Flow drawing stays as it is: swapping
in the exact logo was tried, but the two checkmarks differ in shape and any swap showed both. About 4.5 s; the sound
is the clip's own, levelled to the narration (about -23 LUFS). The renderer adds the 0.3 s dip in and out
(render.intro_fade).

    .venv\\Scripts\\python branding\\make_intro.py "<flow clip.mp4>" [--settle 2.6] [--length 4.5]

--settle: the second the Flow animation has finished (the text fades in just after). Writes assets/intro.mp4; an
existing one is moved aside to assets/intro_before_<date>.mp4, never deleted. The Flow clip is also saved at render
size as assets/intro_flow.mp4, which marks the intro as a Flow clip in each video's source record."""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_branding import AMBER, BODY_FONTS, TITLE_FONTS, WHITE, load_font  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
W, H, FPS = 1920, 1080, 30
TEXT_DELAY, TEXT_IN = 0.2, 0.6


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args], check=True)


def frame(clip: Path, t: float, out: Path) -> Image.Image:
    ffmpeg("-ss", f"{t:.2f}", "-i", str(clip), "-frames:v", "1", "-vf", f"scale={W}:{H}", str(out))
    return Image.open(out).convert("RGB")


def symbol_box(img: Image.Image) -> tuple[int, int, int, int]:
    """Bounding box of the white checkmark and the golden sparkle, ignoring the small stars (thinner than 9 px)."""
    a = np.asarray(img.convert("RGB")).astype(int)
    white = a.min(axis=2) > 200
    gold = (a[..., 0] > 190) & (a[..., 1] > 130) & (a[..., 2] < 140)
    boxes = [Image.fromarray((m * 255).astype("uint8")).filter(ImageFilter.MinFilter(9)).filter(ImageFilter.MaxFilter(9)).getbbox()
             for m in (white, gold)]
    boxes = [b for b in boxes if b]
    if not boxes:
        raise SystemExit("No checkmark or sparkle found in the settled frame: is --settle after the animation?")
    return min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)


def text_layer(box: tuple[int, int, int, int]) -> Image.Image:
    """"Spark and Proof" and the tagline, left-aligned to the right of the symbol and centred on it, as in the
    banner: the title as large as fits, the tagline at the banner's proportion (0.43 of the title)."""
    x0, right = box[2] + 80, W - 110
    title_px = 160
    while load_font(TITLE_FONTS, title_px).getlength("Spark and Proof") > right - x0 and title_px > 60:
        title_px -= 4
    title_font, tag_font = load_font(TITLE_FONTS, title_px), load_font(BODY_FONTS, round(title_px * 0.43))
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    tb = d.textbbox((0, 0), "Spark and Proof", font=title_font)
    gb = d.textbbox((0, 0), "Science, explained with evidence.", font=tag_font)
    gap = round(title_px * 0.24)
    block = (tb[3] - tb[1]) + gap + (gb[3] - gb[1])
    y = (box[1] + box[3]) / 2 - block / 2
    d.text((x0 - tb[0], y - tb[1]), "Spark and Proof", font=title_font, fill=WHITE)
    d.text((x0 - gb[0], y + (tb[3] - tb[1]) + gap - gb[1]), "Science, explained with evidence.", font=tag_font, fill=AMBER)
    return layer


def build(clip: Path, settle: float, length: float, out: Path) -> Path:
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        text_layer(symbol_box(frame(clip, min(settle + 1.0, length), t / "settled.png"))).save(t / "text.png")
        text_at = settle + TEXT_DELAY
        slide = f"-40*pow(1-min(max(t-{text_at:.2f},0)/{TEXT_IN},1),3)"   # eases in from 40 px to the left
        tmp_out = t / "intro.mp4"
        ffmpeg("-i", str(clip),
               "-loop", "1", "-framerate", str(FPS), "-t", f"{length}", "-i", str(t / "text.png"),
               "-filter_complex",
               f"[0:v]scale={W}:{H}:flags=lanczos,fps={FPS},setsar=1,trim=duration={length},setpts=PTS-STARTPTS[v];"
               f"[1:v]format=rgba,fade=t=in:st={text_at:.2f}:d={TEXT_IN}:alpha=1[x];"
               f"[v][x]overlay=x='{slide}':y=0:eval=frame:format=auto,format=yuv420p[o];"
               f"[0:a]atrim=duration={length},asetpts=PTS-STARTPTS,loudnorm=I=-23:TP=-2:LRA=11,"
               f"afade=t=out:st={length - 0.5:.2f}:d=0.5,aresample=48000[a]",
               "-map", "[o]", "-map", "[a]", "-t", f"{length}", "-c:v", "libx264", "-crf", "18", "-preset", "slow",
               "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-movflags", "+faststart", str(tmp_out))
        if out.exists():
            aside = out.with_name(f"intro_before_{date.today():%Y-%m-%d}.mp4")
            n = 2
            while aside.exists():
                aside = out.with_name(f"intro_before_{date.today():%Y-%m-%d}_{n}.mp4")
                n += 1
            out.rename(aside)
            print(f"previous intro kept as {aside.relative_to(ROOT)}")
        shutil.move(str(tmp_out), out)
    # The Flow source, at render size (a 4K original is several times larger and never needed at full size).
    ffmpeg("-i", str(clip), "-vf", f"scale={W}:{H}:flags=lanczos,fps={FPS}", "-c:v", "libx264", "-crf", "18",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", str(out.with_name("intro_flow.mp4")))
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("clip", type=Path)
    ap.add_argument("--settle", type=float, default=2.6, help="second the Flow animation has finished")
    ap.add_argument("--length", type=float, default=4.5, help="intro length in seconds")
    a = ap.parse_args()
    print(build(a.clip, a.settle, a.length, ROOT / "assets" / "intro.mp4"))

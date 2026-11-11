"""Generates Spark and Proof channel art: profile picture, banner and video watermark.

Run: .venv\\Scripts\\python branding\\make_branding.py
The mark is a checkmark (the Proof) whose long stroke ends in a spark (the Spark).
"""
from __future__ import annotations

import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).resolve().parent
NAVY_DEEP = (8, 12, 32)
NAVY = (20, 30, 72)
AMBER = (255, 200, 40)
WHITE = (245, 247, 252)
SS = 4  # supersampling factor for smooth edges

TITLE_FONTS = ["C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf"]
BODY_FONTS = ["C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf"]


def load_font(candidates: list[str], size: int) -> ImageFont.FreeTypeFont:
    for path in candidates:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def radial_background(w: int, h: int, center: tuple[float, float], inner=NAVY, outer=NAVY_DEEP) -> Image.Image:
    """Soft radial glow from `center` (fractions of w, h) out to the corners."""
    img = Image.new("RGB", (w, h), outer)
    glow = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(glow)
    cx, cy = center[0] * w, center[1] * h
    r = max(w, h) * 0.75
    steps = 60
    for i in range(steps):
        k = 1 - i / steps
        d.ellipse([cx - r * k, cy - r * k, cx + r * k, cy + r * k], fill=int(255 * (i / steps) ** 1.6))
    return Image.composite(Image.new("RGB", (w, h), inner), img, glow.filter(ImageFilter.GaussianBlur(max(w, h) // 30)))


def sparkle(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, fill) -> None:
    """Four-point spark: an astroid (x = r cos^3 t, y = r sin^3 t)."""
    pts = [(cx + r * math.cos(t) ** 3, cy + r * math.sin(t) ** 3)
           for t in (i * 2 * math.pi / 240 for i in range(240))]
    draw.polygon(pts, fill=fill)


def draw_mark(size: int, background: bool = True) -> Image.Image:
    """The logo mark on a square canvas of `size` px (drawn at SS x and downscaled)."""
    S = size * SS
    img = radial_background(S, S, (0.5, 0.45)) if background else Image.new("RGBA", (S, S), (0, 0, 0, 0))
    glow_layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    g = ImageDraw.Draw(glow_layer)

    u = S / 800  # design grid: 800 x 800
    # The drawn shapes span roughly (175..750, 105..600) on the grid; scale them about
    # their centre and move it to the canvas centre so a circular crop never clips the spark.
    k = 0.86

    def P(x: float, y: float) -> tuple[float, float]:
        return ((x - 462) * k + 400) * u, ((y - 352) * k + 400) * u

    check = [P(215, 430), P(345, 560), P(545, 320)]
    width = int(78 * k * u)
    d.line(check, fill=WHITE, width=width, joint="curve")
    for x, y in (check[0], check[-1]):
        d.ellipse([x - width / 2, y - width / 2, x + width / 2, y + width / 2], fill=WHITE)

    spark_r = 150 * k * u
    sparkle(g, *P(600, 255), spark_r * 1.25, (*AMBER, 140))
    sparkle(d, *P(600, 255), spark_r, AMBER)
    sparkle(d, *P(655, 400), 34 * k * u, (*AMBER, 220))   # small companion sparks
    sparkle(d, *P(470, 190), 24 * k * u, (*AMBER, 180))

    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(40 * u))
    img = img.convert("RGBA")
    img.alpha_composite(glow_layer)
    img.alpha_composite(layer)
    return img.resize((size, size), Image.LANCZOS)


def profile_picture() -> Path:
    path = OUT / "profile_800.png"
    draw_mark(800).convert("RGB").save(path)
    return path


def watermark() -> Path:
    """150x150 for YouTube's video watermark: the mark on a navy disc, transparent corners."""
    S = 150 * SS
    mark = draw_mark(150)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, S - 1, S - 1], fill=255)
    mask = mask.resize((150, 150), Image.LANCZOS)
    out = Image.new("RGBA", (150, 150), (0, 0, 0, 0))
    out.paste(mark, (0, 0), mask)
    path = OUT / "watermark_150.png"
    out.save(path)
    return path


def starfield(img: Image.Image, n: int, calm: tuple[float, float, float, float], seed: int = 7) -> None:
    """Small stars plus a few amber sparks, sparser inside the `calm` box (x0, y0, x1, y1) behind the text."""
    W, H = img.size
    rng = random.Random(seed)
    d = ImageDraw.Draw(img)
    x0, y0, x1, y1 = calm
    for _ in range(n):
        x, y = rng.uniform(0, W), rng.uniform(0, H)
        if x0 < x < x1 and y0 < y < y1 and rng.random() < 0.8:
            continue
        r = rng.choice([1, 1, 1, 1.5, 2, 2.5])
        d.ellipse([x - r, y - r, x + r, y + r], fill=(220, 230, 255, rng.randint(70, 200)))
    placed = 0
    while placed < max(4, n // 45):
        x, y = rng.uniform(0, W), rng.uniform(0, H)
        if x0 - 40 < x < x1 + 40 and y0 - 40 < y < y1 + 40:
            continue
        sparkle(d, x, y, rng.uniform(8, 16), (*AMBER, 150))
        placed += 1


def lockup(img: Image.Image, cx: int, cy: int, mark_size: int, title_px: int, tag_px: int, gap: int = 16) -> tuple[int, int, int, int]:
    """Mark + "Spark and Proof" + tagline, centred on (cx, cy). Returns the bounding box."""
    mark = draw_mark(mark_size, background=False)
    title_font = load_font(TITLE_FONTS, title_px)
    tag_font = load_font(BODY_FONTS, tag_px)
    title, tag = "Spark and Proof", "Science, explained with evidence."
    d = ImageDraw.Draw(img)
    tb = d.textbbox((0, 0), title, font=title_font)
    gb = d.textbbox((0, 0), tag, font=tag_font)
    line_gap = round(title_px * 0.24)
    text_w = max(tb[2] - tb[0], gb[2] - gb[0])
    total_w = mark_size + gap + text_w
    x0 = cx - total_w // 2
    block_h = (tb[3] - tb[1]) + line_gap + (gb[3] - gb[1])
    y_text = cy - block_h // 2
    img.alpha_composite(mark, (x0, cy - mark_size // 2))
    tx = x0 + mark_size + gap
    d.text((tx - tb[0], y_text - tb[1]), title, font=title_font, fill=WHITE)
    d.text((tx - gb[0], y_text + (tb[3] - tb[1]) + line_gap - gb[1]), tag, font=tag_font, fill=AMBER)
    return x0, cy - max(mark_size, block_h) // 2, x0 + total_w, cy + max(mark_size, block_h) // 2


def banner() -> Path:
    """2048x1152. All text and the mark sit inside YouTube's central 1235x338 safe area."""
    W, H = 2048, 1152
    img = radial_background(W, H, (0.5, 0.5)).convert("RGBA")
    safe_x0, safe_y0 = (W - 1235) // 2, (H - 338) // 2
    starfield(img, 420, (W / 2 - 600, H / 2 - 260, W / 2 + 600, H / 2 + 260))
    lockup(img, W // 2, H // 2, mark_size=300, title_px=108, tag_px=46)

    path = OUT / "banner_2048x1152.png"
    img.convert("RGB").save(path)

    # Preview with the safe area outlined, for checking only (do not upload).
    preview = img.copy()
    ImageDraw.Draw(preview).rectangle([safe_x0, safe_y0, safe_x0 + 1235, safe_y0 + 338], outline=(255, 80, 80, 255), width=3)
    preview.convert("RGB").save(OUT / "banner_safe_area_preview.png")
    return path


def x_header() -> Path:
    """1500x500 X (Twitter) header. The profile picture covers the lower-left corner and phones
    crop roughly 60 px off the top and bottom, so the lockup sits centre-right and mid-height."""
    W, H = 1500, 500
    img = radial_background(W, H, (0.57, 0.46)).convert("RGBA")
    calm = (440, 90, 1270, 370)
    starfield(img, 260, calm, seed=11)
    lockup(img, 855, 235, mark_size=170, title_px=74, tag_px=32, gap=10)
    path = OUT / "x_header_1500x500.png"
    img.convert("RGB").save(path)

    preview = img.copy()
    d = ImageDraw.Draw(preview)
    d.rectangle([0, 60, W - 1, H - 60], outline=(255, 80, 80, 255), width=2)          # phone crop
    d.ellipse([30, 330, 330, 630], outline=(255, 80, 80, 255), width=2)              # where the avatar sits
    preview.convert("RGB").save(OUT / "x_header_preview.png")
    return path


ARTWORK = {"profile": profile_picture, "banner": banner, "watermark": watermark, "x_header": x_header}

if __name__ == "__main__":
    import sys

    # e.g. `make_branding.py x_header` regenerates one piece; no arguments regenerates everything.
    for name in sys.argv[1:] or ARTWORK:
        print(ARTWORK[name]())

"""Explainer graphics drawn in code: for what no stock library shows (an equation, a scale, a chain of steps, a
count), and as pattern breaks. Planned once per script into graphics.json; assets.make_shots uses them in place of
footage. Every word on a graphic comes from the line it plays under."""
from __future__ import annotations

import json
import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from ..config import Config
from ..llm import LLM
from ..schemas import Graphics, GraphicSpec, Script
from .assets import LABEL_FONT

NAVY, GRID, PANEL = (11, 22, 38), (22, 38, 60), (24, 40, 64)
WHITE, MUTED, ACCENT, RED = (245, 247, 250), (160, 175, 195), (255, 214, 10), (240, 84, 84)
MAX_SHARE = 0.2   # at most this share of a script's lines: graphics break up the footage, they don't replace it

KINDS = """Kinds of graphic (`kind`, then how to fill `title`, `items` and `highlight`):
- equation: items are 1-3 short lines of maths; highlight is the part to mark in red if the line is about an error.
- scale: a number line. items are "value|label" with value between 0 and 1, e.g. "0.5|1/2: the line".
- counter: big numbers. items are 1-3 of "number|what it counts", e.g. "722|papers posted".
- chain: linked steps, left to right. items are 3-5 steps of 1-3 words; highlight is a step that fails, if any.
- compare: two columns. items are two of "heading|point; point".
- statement: one short phrase as title; items may hold one attribution, e.g. "Hector Pasten".
`title` is at most 6 words."""


def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(LABEL_FONT), size)


def _canvas(w: int, h: int) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("RGB", (w, h), NAVY)
    d = ImageDraw.Draw(img)
    step = h // 12
    for x in range(0, w, step):
        d.line([(x, 0), (x, h)], fill=GRID)
    for y in range(0, h, step):
        d.line([(0, y), (w, y)], fill=GRID)
    return img, d


def _fit(d: ImageDraw.ImageDraw, text: str, size: int, width: int) -> ImageFont.FreeTypeFont:
    while size > 18 and d.textlength(text, font=_font(size)) > width:
        size -= 2
    return _font(size)


def _centred(d: ImageDraw.ImageDraw, text: str, y: int, w: int, size: int, fill: tuple, width: int | None = None) -> None:
    f = _fit(d, text, size, width or int(w * 0.84))
    d.text(((w - d.textlength(text, font=f)) / 2, y), text, font=f, fill=fill)


def _wrap(d: ImageDraw.ImageDraw, text: str, f: ImageFont.FreeTypeFont, width: int) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        if cur and d.textlength(f"{cur} {word}", font=f) > width:
            lines.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}".strip()
    return lines + [cur] if cur else lines


def _title(d: ImageDraw.ImageDraw, spec: GraphicSpec, w: int, h: int) -> None:
    if spec.title:
        _centred(d, spec.title, int(h * 0.1), w, int(h * 0.062), ACCENT)


def _pair(item: str) -> tuple[str, str]:
    a, _, b = item.partition("|")
    return a.strip(), b.strip()


def _equation(d, spec, w, h):
    _title(d, spec, w, h)
    rows = spec.items[:3] or [spec.title]
    size = int(h * 0.11)
    y = int(h * 0.5 - len(rows) * size * 0.75)
    for row in rows:
        f = _fit(d, row, size, int(w * 0.84))
        x = (w - d.textlength(row, font=f)) / 2
        cut = row.find(spec.highlight) if spec.highlight else -1
        if cut < 0:
            d.text((x, y), row, font=f, fill=WHITE)
        else:
            head, mark = row[:cut], spec.highlight
            d.text((x, y), head, font=f, fill=WHITE)
            mx = x + d.textlength(head, font=f)
            d.text((mx, y), mark, font=f, fill=RED)
            mw = d.textlength(mark, font=f)
            d.text((mx + mw, y), row[cut + len(mark):], font=f, fill=WHITE)
            d.rounded_rectangle([mx - 14, y - 6, mx + mw + 14, y + size * 1.3], radius=18, outline=RED, width=5)
        y += int(size * 1.5)


def _scale(d, spec, w, h):
    _title(d, spec, w, h)
    x0, x1, y = int(w * 0.1), int(w * 0.9), int(h * 0.56)
    d.line([(x0, y), (x1, y)], fill=WHITE, width=6)
    points = []
    for item in spec.items[:4]:
        value, label = _pair(item)
        try:
            points.append((float(value), label))
        except ValueError:
            continue
    f = _font(int(h * 0.04))
    for n, (value, label) in enumerate(sorted(points)):
        x = x0 + (x1 - x0) * max(0.0, min(1.0, value))
        colour = ACCENT if spec.highlight and spec.highlight in label else WHITE
        d.line([(x, y - 34), (x, y + 34)], fill=colour, width=7)
        lines = _wrap(d, label, f, int(w * 0.2))
        ty = y - 60 - len(lines) * int(h * 0.05) if n % 2 else y + 50
        for line in lines:
            d.text((min(max(x - d.textlength(line, font=f) / 2, 24), w - 24 - d.textlength(line, font=f)), ty), line, font=f, fill=colour)
            ty += int(h * 0.05)


def _counter(d, spec, w, h):
    _title(d, spec, w, h)
    items = [_pair(i) for i in spec.items[:3]]
    col = w / max(len(items), 1)
    for n, (number, label) in enumerate(items):
        cx = col * (n + 0.5)
        f = _fit(d, number, int(h * 0.2), int(col * 0.9))
        d.text((cx - d.textlength(number, font=f) / 2, h * 0.36), number, font=f, fill=RED if number == spec.highlight else WHITE)
        lf = _font(int(h * 0.04))
        ty = int(h * 0.62)
        for line in _wrap(d, label, lf, int(col * 0.86)):
            d.text((cx - d.textlength(line, font=lf) / 2, ty), line, font=lf, fill=MUTED)
            ty += int(h * 0.052)


def _chain(d, spec, w, h):
    _title(d, spec, w, h)
    steps = spec.items[:5]
    gap = int(w * 0.03)
    box = (int(w * 0.88) - gap * (len(steps) - 1)) // max(len(steps), 1)
    x, y0, y1 = int(w * 0.06), int(h * 0.4), int(h * 0.64)
    f = _font(int(h * 0.036))
    for n, step in enumerate(steps):
        bad = bool(spec.highlight) and spec.highlight.lower() in step.lower()
        d.rounded_rectangle([x, y0, x + box, y1], radius=22, fill=PANEL, outline=RED if bad else ACCENT, width=5)
        lines = _wrap(d, step, f, box - 28)
        ty = (y0 + y1) / 2 - len(lines) * h * 0.024
        for line in lines:
            d.text((x + (box - d.textlength(line, font=f)) / 2, ty), line, font=f, fill=WHITE)
            ty += h * 0.048
        if n < len(steps) - 1:
            d.line([(x + box, (y0 + y1) / 2), (x + box + gap, (y0 + y1) / 2)], fill=RED if bad else ACCENT, width=6)
        x += box + gap


def _compare(d, spec, w, h):
    _title(d, spec, w, h)
    half = int(w * 0.41)
    for n, item in enumerate(spec.items[:2]):
        head, body = _pair(item)
        x = int(w * 0.07) + n * (half + int(w * 0.04))
        d.rounded_rectangle([x, h * 0.27, x + half, h * 0.84], radius=26, fill=PANEL, outline=ACCENT if n == 0 else WHITE, width=4)
        hf = _fit(d, head, int(h * 0.052), half - 50)
        d.text((x + (half - d.textlength(head, font=hf)) / 2, h * 0.32), head, font=hf, fill=ACCENT if n == 0 else WHITE)
        bf, ty = _font(int(h * 0.04)), int(h * 0.45)
        for point in [p.strip() for p in body.split(";") if p.strip()]:
            for line in _wrap(d, point, bf, half - 70):
                d.text((x + 35, ty), line, font=bf, fill=WHITE)
                ty += int(h * 0.053)
            ty += int(h * 0.02)


def _statement(d, spec, w, h):
    f = _font(int(h * 0.1))
    lines = _wrap(d, spec.title, f, int(w * 0.8))
    y = h * 0.5 - len(lines) * h * 0.075
    for line in lines:
        d.text(((w - d.textlength(line, font=f)) / 2, y), line, font=f, fill=WHITE)
        y += h * 0.135
    if spec.items:
        _centred(d, spec.items[0], int(y + h * 0.03), w, int(h * 0.042), ACCENT)


DRAW = {"equation": _equation, "scale": _scale, "counter": _counter, "chain": _chain, "compare": _compare,
        "statement": _statement}


def draw(spec: GraphicSpec, w: int, h: int) -> Image.Image:
    img, d = _canvas(w, h)
    DRAW.get(spec.kind, _statement)(d, spec, w, h)
    return img


def load(d: Path) -> dict:
    """{"lines": {line index: GraphicSpec}, "symbol": thumbnail symbol}."""
    f = d / "graphics.json"
    data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    return {"lines": {int(k): GraphicSpec(**v) for k, v in data.get("lines", {}).items()}, "symbol": data.get("symbol", "")}


def _save(d: Path, data: dict) -> None:
    (d / "graphics.json").write_text(json.dumps(
        {"lines": {str(k): v.model_dump() for k, v in sorted(data["lines"].items())}, "symbol": data["symbol"]},
        indent=1, ensure_ascii=False), encoding="utf-8")


def _ask(cfg: Config, llm: LLM, script: Script, intro: str) -> Graphics:
    lines = script.lines()
    prompt = (intro + "\n\n" + KINDS + "\n\nUse only words, numbers and claims from the narration of that line; "
              "never add a fact. Script lines:\n"
              + "\n".join(f"Line {i}: {l.narration} [visual note: {l.visual}]" for i, l in enumerate(lines)))
    return llm.parse(system="You design simple explainer graphics for an educational science channel.", prompt=prompt,
                     schema=Graphics, effort=cfg.settings["llm"]["judge_effort"], fake=lambda: Graphics(graphics=[]))


def plan(cfg: Config, llm: LLM, script: Script, d: Path) -> int:
    """Chooses the lines that need a graphic, once per script. Returns how many were chosen."""
    if (d / "graphics.json").exists():
        return 0
    n = len(script.lines())
    result = _ask(cfg, llm, script, (
        f"Choose at most {int(n * MAX_SHARE)} lines that footage can't show well, and design a graphic for each: "
        "worked maths, numbers on a scale, counts, a chain of reasoning, a comparison, a key definition. Spread them "
        "through the video, about one a minute, so they also break up the footage. Skip lines a real photo or clip "
        "can show. Also give `symbol`: the single character or short number that is the video's visual hook, for "
        "the thumbnail, if the video's subject is abstract and a photo couldn't show it; else leave it empty."))
    chosen = {g.line: g for g in result.graphics if 0 <= g.line < n and g.kind in DRAW
              and not (d / "ai_clips" / f"line_{g.line:03d}.mp4").exists()}   # a made clip stays in use
    _save(d, {"lines": dict(list(chosen.items())[:int(n * MAX_SHARE)]), "symbol": result.symbol.strip()})
    return len(chosen)


def add(cfg: Config, llm: LLM, script: Script, d: Path, lines: list[int]) -> list[int]:
    """Explainer cards for these lines, merged into graphics.json: lines whose point no video clip can show (Gate 1
    sends them here instead of to Google Flow). Returns the lines that got a card; a line with a made clip keeps it."""
    n = len(script.lines())
    want = [i for i in lines if 0 <= i < n and not (d / "ai_clips" / f"line_{i:03d}.mp4").exists()]
    if not want:
        return []
    current = load(d)
    result = _ask(cfg, llm, script, (
        f"Design an explainer graphic for each of these lines, and only these: {', '.join(map(str, want))}. Their "
        "point is a claim, a number, a comparison, a record or reasoning that video can't show, so the card must make "
        "that point plainly with the line's own words and numbers."))
    new = {g.line: g for g in result.graphics if g.line in want and g.kind in DRAW}
    _save(d, {"lines": current["lines"] | new, "symbol": current["symbol"]})
    return sorted(new)


def thumbnail_bg(symbol: str, out: Path, w: int = 1280, h: int = 720) -> None:
    """Thumbnail background for abstract subjects: a wall of pages with one bright, circled symbol."""
    rng = random.Random(symbol)
    img = Image.new("RGB", (w, h), (9, 16, 30))
    for _ in range(46):
        page = Image.new("RGBA", (230, 310), (226, 230, 236, 255))
        pd = ImageDraw.Draw(page)
        for y in range(28, 290, 19):
            pd.line([(22, y), (rng.randint(120, 208), y)], fill=(150, 158, 172, 255), width=4)
        page = page.rotate(rng.uniform(-14, 14), expand=True, resample=Image.BICUBIC)
        shade = Image.new("RGBA", page.size, (8, 14, 28, rng.randint(90, 170)))
        page = Image.alpha_composite(page, Image.composite(shade, Image.new("RGBA", page.size, (0, 0, 0, 0)), page.getchannel("A")))
        img.paste(page, (rng.randint(-60, w - 120), rng.randint(-90, h - 140)), page)
    dark = Image.new("L", (w, h), 0)
    ImageDraw.Draw(dark).rectangle([0, 0, int(w * 0.62), h], fill=175)
    dark = dark.filter(ImageFilter.GaussianBlur(70))
    img = Image.composite(Image.new("RGB", (w, h), (6, 12, 24)), img, dark)
    d = ImageDraw.Draw(img)
    cx, cy, r = int(w * 0.79), int(h * 0.5), int(h * 0.3)
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([cx - r - 30, cy - r - 30, cx + r + 30, cy + r + 30], fill=(240, 84, 84, 90))
    img.paste(glow.filter(ImageFilter.GaussianBlur(40)), (0, 0), glow.filter(ImageFilter.GaussianBlur(40)))
    d = ImageDraw.Draw(img)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(14, 22, 38), outline=RED, width=16)
    if symbol in ("-", "−", "–"):
        d.rounded_rectangle([cx - r * 0.58, cy - 20, cx + r * 0.58, cy + 20], radius=14, fill=RED)
    else:
        f = _fit(d, symbol, int(r * 1.3), int(r * 1.5))
        box = d.textbbox((0, 0), symbol, font=f)
        d.text((cx - (box[0] + box[2]) / 2, cy - (box[1] + box[3]) / 2), symbol, font=f, fill=RED)
    img.save(out, quality=92)

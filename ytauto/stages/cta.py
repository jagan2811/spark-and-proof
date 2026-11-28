"""The call to action: a silent, branded badge (Like, Comment, Subscribe) that slides into the lower right of the
picture, so it never interrupts the narration or adds a second to the video. It shows twice: once part way through
(render.cta.mid_share of the running time, at the start of a line) and over the spoken outro, which already asks
viewers to subscribe. The lower left stays free for the on-screen labels.

It is drawn on the finished shot clips, before they are joined, so it works the same over stock footage, Flow clips,
photos and cards. Settings: render.cta in config/settings.yaml (enabled, mid_share, seconds, titles)."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from ..config import Config
from ..media_tools import ffmpeg
from .assets import ACCENT, ICON_FONT, _label_font, _layer, icon_codepoints

DEFAULTS = {"enabled": True, "mid_share": 0.35, "seconds": 5.0,
            "mid_title": "Enjoying the evidence?", "outro_title": "Tell us what you think"}
IN_S, OUT_S, SLIDE_PX = 0.45, 0.4, 90
CHIPS = (("thumb_up", "Like", False), ("chat_bubble_outline", "Comment", False),
         ("notifications_active", "Subscribe", True))


def settings(cfg: Config) -> dict:
    return DEFAULTS | ((cfg.settings.get("render") or {}).get("cta") or {})


def windows(cfg: Config, shots: list[dict]) -> list[dict]:
    """When the badge shows: [{"start", "seconds", "kind"}] on the timeline the shots make. The mid-video one
    starts half a second into the first line that begins at or after mid_share of the running time (never on the
    channel intro, never in the last line); the outro one covers the spoken outro, the script's last line."""
    s = settings(cfg)
    if not s["enabled"] or not shots:
        return []
    starts, t = [], 0.0
    for shot in shots:
        starts.append(t)
        t += shot["duration"]
    lines = [sh["line"] for sh in shots if sh.get("line") is not None]
    if not lines:   # shots not tied to script lines: no outro to find, so no badge
        return []
    total, last = t, max(lines)
    outro = next(st for st, sh in zip(starts, shots) if sh.get("line") == last and not sh.get("intro"))
    out = []
    if s["mid_share"] > 0:
        target = s["mid_share"] * total
        mid = next((st for st, sh in zip(starts, shots) if st >= target and sh.get("variant") == 0
                    and not sh.get("intro") and sh.get("line") not in (None, last)), None)
        if mid is not None and mid + 0.5 + s["seconds"] <= outro:
            out.append({"start": round(mid + 0.5, 3), "seconds": float(s["seconds"]), "kind": "mid"})
    if total - outro >= 1.5:
        out.append({"start": round(outro, 3), "seconds": round(total - outro, 3), "kind": "outro"})
    return out


def badge(title: str, w: int, h: int) -> Image.Image:
    """A full-frame RGBA overlay in the labels' style: a dark glass panel in the lower right with a yellow edge, a
    short title, and three chips: Like, Comment, and Subscribe as the yellow button."""
    k = h / 1080
    codes = icon_codepoints()
    icon_font = ImageFont.truetype(str(ICON_FONT), round(40 * k)) if ICON_FONT.exists() else None
    f, tf = _label_font(round(34 * k)), _label_font(round(28 * k))
    pad, gap, ch, cr = round(22 * k), round(14 * k), round(64 * k), round(32 * k)
    widths = [round((48 * k if codes.get(icon) and icon_font else 0) + f.getlength(text) + 44 * k) for icon, text, _ in CHIPS]
    pw = max(sum(widths) + gap * (len(CHIPS) - 1), round(tf.getlength(title))) + 2 * pad
    th = round(40 * k) if title else 0
    ph = pad + th + ch + pad
    x0, y0 = w - round(90 * k) - pw, h - round(70 * k) - ph
    box, r = (x0, y0, x0 + pw, y0 + ph), round(26 * k)

    img = _layer(w, h)
    shadow = _layer(w, h)
    ImageDraw.Draw(shadow).rounded_rectangle((box[0], box[1] + 10 * k, box[2], box[3] + 10 * k), r, fill=(0, 0, 0, 130))
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(18 * k)))
    grad = Image.new("RGBA", (pw, ph))   # the same dark glass as the labels
    gd = ImageDraw.Draw(grad)
    for y in range(ph):
        t = y / ph
        gd.line((0, y, pw, y), fill=(round(46 - 32 * t), round(46 - 32 * t), round(52 - 34 * t), round(205 + 20 * t)))
    mask = Image.new("L", (pw, ph), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, pw - 1, ph - 1), r, fill=255)
    panel = _layer(w, h)
    panel.paste(grad, (x0, y0), mask)
    pd = ImageDraw.Draw(panel)
    pd.rounded_rectangle(box, r, outline=(255, 255, 255, 45), width=max(1, round(1.5 * k)))
    img.alpha_composite(panel)
    edge = _layer(w, h)   # yellow edge hugging the right end, mirroring the labels' left edge
    ImageDraw.Draw(edge).rounded_rectangle(box, r, outline=ACCENT + (255,), width=round(5 * k))
    keep = _layer(w, h)
    keep.paste(edge.crop((box[2] - round(2.2 * r), 0, w, h)), (box[2] - round(2.2 * r), 0))
    img.alpha_composite(keep)

    d = ImageDraw.Draw(img)
    if title:
        d.text((x0 + pad, y0 + pad + th / 2 - 4 * k), title, font=tf, fill=(235, 235, 240, 255), anchor="lm")
    x, cy = x0 + pad, y0 + pad + th + ch / 2
    for (icon, text, main), cw in zip(CHIPS, widths):
        chip = (x, cy - ch / 2, x + cw, cy + ch / 2)
        fill, ink = (ACCENT + (255,), (20, 20, 24, 255)) if main else ((255, 255, 255, 28), (248, 248, 248, 255))
        d.rounded_rectangle(chip, cr, fill=fill, outline=None if main else (255, 255, 255, 70), width=max(1, round(2 * k)))
        tx = x + round(22 * k)
        if (glyph := codes.get(icon)) and icon_font:
            d.text((tx + 18 * k, cy), glyph, font=icon_font, fill=ink, anchor="mm")
            tx += round(48 * k)
        d.text((tx, cy), text, font=f, fill=ink, anchor="lm")
        x += cw + gap
    return img


def animation(cfg: Config, title: str, seconds: float, out: Path) -> Path:
    """The badge as a short clip with transparency: it slides in from the right with an ease-out while fading in,
    holds, and fades out before the window ends."""
    r = cfg.settings["render"]
    w, h, fps = r["width"], r["height"], r["fps"]
    png = out.with_suffix(".png")
    badge(title, w, h).save(png)
    fades = f"fade=t=in:st=0:d={IN_S}:alpha=1"
    if seconds > IN_S + OUT_S + 0.5:
        fades += f",fade=t=out:st={seconds - OUT_S:.3f}:d={OUT_S}:alpha=1"
    slide = f"{SLIDE_PX}*pow(1-min(t/{IN_S},1),3)"
    ffmpeg("-f", "lavfi", "-i", f"color=c=black@0.0:s={w}x{h}:r={fps}:d={seconds:.3f},format=rgba",
           "-loop", "1", "-framerate", str(fps), "-t", f"{seconds:.3f}", "-i", str(png),
           "-filter_complex", f"[1:v]format=rgba,{fades}[b];[0:v][b]overlay=x='{slide}':y=0:eval=frame:format=auto,format=rgba[o]",
           "-map", "[o]", "-c:v", "qtrle", "-t", f"{seconds:.3f}", str(out))
    png.unlink(missing_ok=True)
    return out


def apply(cfg: Config, shots: list[dict], names: list[str], cwd: Path, codec: list[str]) -> list[dict]:
    """Draws each window's badge over the shot clips it spans (clip_NNN.mp4 in `cwd`, re-encoded in place with the
    renderer's codec settings and frame count, so the clips still join without re-encoding). Returns the windows."""
    found = windows(cfg, shots)
    if not found:
        return []
    s, fps = settings(cfg), cfg.settings["render"]["fps"]
    starts, t = [], 0.0
    for shot in shots:
        starts.append(t)
        t += shot["duration"]
    for n, win in enumerate(found):
        anim = animation(cfg, s["mid_title"] if win["kind"] == "mid" else s["outro_title"], win["seconds"],
                         cwd / f"_cta_{n}.mov")
        a, b = win["start"], win["start"] + win["seconds"]
        for i, (st, shot) in enumerate(zip(starts, shots)):
            end = st + shot["duration"]
            if end <= a or st >= b:
                continue
            # The badge clip starts `a - st` seconds into this shot (or this shot starts part way through the badge).
            offset = ["-itsoffset", f"{a - st:.3f}"] if a > st else ["-ss", f"{st - a:.3f}"]
            frames = max(1, round(shot["duration"] * fps))
            src, tmp = cwd / names[i], cwd / f"_cta_{names[i]}"
            ffmpeg("-i", str(src), *offset, "-i", str(anim), "-filter_complex",
                   "[0:v][1:v]overlay=x=0:y=0:eof_action=pass:format=auto,format=yuv420p[o]",
                   "-map", "[o]", "-an", "-frames:v", str(frames), *codec, str(tmp))
            tmp.replace(src)
        anim.unlink(missing_ok=True)
    return found

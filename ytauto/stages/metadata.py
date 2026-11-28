"""Stage 6: titles, description (with chapters, sources, credits), tags and thumbnail variants."""
from __future__ import annotations

import textwrap
from pathlib import Path

from PIL import ImageStat, Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from .. import niche
from ..config import Config
from ..llm import LLM
from ..schemas import Script, VideoMetadata
from .assets import LABEL_FONT, cover, font, load_image


def generate(cfg: Config, llm: LLM, script: Script, chapters: list[tuple[str, str]], credits: list[str],
             avoid: list[str] = (), feedback: list[str] = (), hashtags: list[str] = (), seo: dict | None = None) -> dict:
    """`avoid`: thumbnail texts the checklist review rejected, with the reason, so the next set differs.
    `feedback`: failed title/thumbnail items from the Virality Score, to address in this set."""
    prompt = (
        "Write YouTube metadata for this video.\n"
        "- titles: 5 candidates, best first, each under 60 characters; curiosity plus clarity, no misleading promise; "
        "each title and thumbnail text should complement each other, not repeat the same words.\n"
        "- description: 2 short opening lines that restate the hook and the payoff, then a 3-5 sentence summary. "
        "Do not include chapters, sources or hashtags (added separately).\n"
        "- tags: 8-12, including common misspellings and related search phrases.\n"
        "- thumbnail_texts: 3 variants, 3-5 words each, readable at phone size. Each must agree with what the video "
        "concludes: never claim something the video goes on to refute.\n"
        "- thumbnail_query: a 1-3 word stock photo search for the thumbnail background: the video's most "
        "recognisable, photographable subject (e.g. 'Burj Khalifa', 'submarine', 'honeybee').\n"
        "- pinned_comment: a comment the channel will pin under the video, at most 300 characters: one line of thanks "
        "or a short extra fact from the script, then ONE specific question viewers can argue about from their own view "
        "(e.g. which explanation they find most convincing and why). No 'like and subscribe', no links, no emoji.\n\n"
        + ("Reviewer feedback on the last title and thumbnail, address all of it:\n"
           + "\n".join(f"- {f}" for f in feedback) + "\n\n" if feedback else "")
        + ("Do not reuse these rejected thumbnail texts:\n" + "\n".join(f"- {a}" for a in avoid) + "\n\n" if avoid else "")
        + (f"Search terms from the title plan, to use naturally in the description and tags: primary "
           f"\"{seo.get('primary_keyword', '')}\"; also {', '.join(seo.get('secondary_keywords', []))}; people search "
           f"{', '.join(seo.get('search_phrases', []))}. Open the description with: {seo.get('opening_sentence', '')}\n\n"
           if seo else "")
        + f"Script:\n{script.model_dump_json(indent=1)}"
    )
    n = cfg.niche
    meta = llm.parse(system=f"You package videos for the YouTube channel '{n['channel_name']}' ({n['channel_handle']}): "
                            f"{n['tagline']}\nTone: {niche.tone_text(n)}\nPackaging rules: {niche.packaging_text(n)}\n"
                            f"{niche.editorial_text(n)}",
                     prompt=prompt, schema=VideoMetadata, effort=cfg.settings["llm"]["judge_effort"],
                     fake=lambda: VideoMetadata(titles=[script.title], description=f"{script.title}\n\nDry-run description.",
                                                tags=["technology", "explained"], thumbnail_texts=[script.thumbnail_text]))
    head = [meta.description.strip(), f"{n['channel_name']} ({n['channel_handle']}): {n['tagline']}"]
    if chapters:
        head.append("Chapters\n" + "\n".join(f"{t} {h}" for t, h in chapters))
    if hashtags:
        head.append(" ".join(f"#{h}" for h in hashtags))
    # Titles and thumbnail texts that break the channel's red lines or misspell its name are dropped, never shipped.
    clean = [t for t in meta.titles if len(t) <= 60 and not niche.red_lines(t) and not niche.brand_problems(n, t)]
    meta.thumbnail_texts = [t for t in meta.thumbnail_texts if not niche.red_lines(t)] or meta.thumbnail_texts[:0]
    return {"titles": clean[:5] or [script.title[:60]],
            "description": assemble_description(head, script.sources, credits), "tags": meta.tags[:15],
            "thumbnail_texts": meta.thumbnail_texts[:3], "thumbnail_query": meta.thumbnail_query,
            "pinned_comment": meta.pinned_comment.strip()[:500] if not niche.red_lines(meta.pinned_comment) else ""}


DESCRIPTION_LIMIT = 4900   # YouTube's limit is 5,000 characters


def assemble_description(head: list[str], sources: list[str], credits: list[str]) -> str:
    """Summary, tagline and chapters, then as many whole source lines as fit, then the visuals credit.
    Hundreds of per-clip credits rarely fit; Pixabay/Pexels need no attribution, so then just name the libraries."""
    libraries = sorted({c.split(" on ", 1)[-1].split(":", 1)[0] for c in credits})
    stock = [l for l in libraries if l != "Google Flow"]
    short = [f"Visuals: stock footage and photos from {', '.join(stock)}."
             + (" Some clips are AI-generated with Veo on Google Flow." if len(stock) < len(libraries) else "")] if credits else []
    budget = DESCRIPTION_LIMIT - len("\n\n".join(head + short)) - len("\n\nSources")
    lines = [f"- {s}" for s in sources]
    kept = []
    for line in lines:
        if len("\n".join(kept + [line])) + 40 > budget:   # room for the "and N more" line
            break
        kept.append(line)
    if len(kept) < len(lines):
        kept.append(f"- and {len(lines) - len(kept)} more, left out for length")
    parts = head + (["Sources\n" + "\n".join(kept)] if kept else [])
    full = ["Visuals\n" + "\n".join(credits)] if credits else []
    fits = len("\n\n".join(parts + full)) <= DESCRIPTION_LIMIT
    return "\n\n".join(parts + (full if fits else short))[:DESCRIPTION_LIMIT]


# Thumbnail text: white Segoe UI Black (Windows), else the channel's Poppins, else any bold system font.
THUMB_FONTS = [Path("C:/Windows/Fonts/seguibl.ttf"), LABEL_FONT]


def _thumb_font(size: int) -> ImageFont.FreeTypeFont:
    path = next((p for p in THUMB_FONTS if p.exists()), None)
    return ImageFont.truetype(str(path), size) if path else font(size)


def _fit_thumb_text(text: str, max_w: int = 600, max_h: int = 420) -> tuple[str, ImageFont.FreeTypeFont]:
    """The line breaks (up to 3 lines) that allow the biggest text inside the left half, clear of the subject."""
    best = None
    # Strict first; if no wrap meets the rules (say "AI" must end up alone, or a word is too long), take the best
    # wrap of up to 3 lines anyway, then any wrap at all, rather than fail.
    for width, rules in [(w, r) for r in (2, 1, 0) for w in range(6, 16)]:
        if best and best[4] > rules:
            break
        wrapped = textwrap.fill(text, width, break_long_words=False, break_on_hyphens=False) or text
        lines = wrapped.splitlines()
        # Never strand a short word ("OF") on its own line or split a number from its unit ("57 / BAR").
        if (rules >= 1 and len(lines) > 3) or (rules == 2 and (any(len(l) <= 2 for l in lines)
                                                              or any(l.split()[-1][0].isdigit() for l in lines[:-1]))):
            continue
        size = 150
        while size > 60:
            f = _thumb_font(size)
            if max(f.getlength(l) for l in lines) <= max_w and len(lines) * size * 1.08 <= max_h:
                break
            size -= 4
        # Another line must buy clearly bigger text (15%); otherwise fewer, fuller lines read better.
        if not best or (len(lines) <= best[3] and size > best[0]) or size > best[0] * 1.15:
            best = (size, wrapped, f, len(lines), rules)
    return best[1], best[2]


def text_scrim(img: Image.Image, box: tuple[int, int, int, int]) -> Image.Image:
    """A soft dark shade behind the text only, as strong as the picture under the text needs: none on an already dark
    area, more on a bright one. The rest of the picture keeps its full brightness (a dimmed thumbnail reads as dull in
    the feed; both early videos had one and earned 2.6-2.7% CTR)."""
    x0, y0, x1, y1 = box
    region = img.convert("L").crop((max(0, x0), max(0, y0), min(img.width, x1), min(img.height, y1)))
    lum = ImageStat.Stat(region).mean[0] if region.width and region.height else 0
    alpha = int(max(0, min(170, (lum - 70) * 1.3)))   # dark area (luminance 70 or less): no shade at all
    if not alpha:
        return img
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((x0 - 40, y0 - 30, x1 + 60, y1 + 40), radius=60, fill=alpha)
    shade = Image.new("RGBA", img.size, (0, 0, 0, 255))
    shade.putalpha(mask.filter(ImageFilter.GaussianBlur(45)))
    out = img.copy()
    out.alpha_composite(shade)
    return out


def thumbnails(texts: list[str], background: Path, out_dir: Path, brightness: float = 1.0,
               backgrounds: list[Path | None] | None = None, brightnesses: list[float] | None = None) -> list[str]:
    """1280x720 JPEGs: the background at full brightness (a subject photo, else an unlabelled shot), big white text
    on the left half with a shade behind it only where the picture is bright. `backgrounds` gives a background per
    thumbnail (a concept's own image); an empty text draws no words, for a concept whose picture says it alone."""
    names = []
    for i, text in enumerate(texts or ["Explained"], 1):
        bg = (backgrounds[i - 1] if backgrounds and i - 1 < len(backgrounds) and backgrounds[i - 1] else background)
        level = brightnesses[i - 1] if brightnesses and i - 1 < len(brightnesses) else brightness
        img = ImageEnhance.Brightness(cover(load_image(bg), 1280, 720)).enhance(level).convert("RGBA")
        if not text.strip():
            name = f"thumb_{i}.jpg"
            img.convert("RGB").save(out_dir / name, quality=90)
            names.append(name)
            continue
        wrapped, f = _fit_thumb_text(text.upper())
        tb = ImageDraw.Draw(img).multiline_textbbox((60, 70), wrapped, font=f, spacing=8, stroke_width=4)
        img = text_scrim(img, tb)
        shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(shadow).multiline_text((66, 82), wrapped, font=f, fill=(0, 0, 0, 200), spacing=8)
        img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(10)))
        ImageDraw.Draw(img).multiline_text((60, 70), wrapped, font=f, fill=(255, 255, 255), stroke_width=4,
                                           stroke_fill=(0, 0, 0), spacing=8)
        name = f"thumb_{i}.jpg"
        img.convert("RGB").save(out_dir / name, quality=90)   # well under YouTube's 2 MB thumbnail limit
        names.append(name)
    return names

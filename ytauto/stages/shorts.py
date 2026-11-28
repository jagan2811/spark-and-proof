"""A YouTube Short cut from the finished video, and hashtags researched from what's working now on YouTube."""
from __future__ import annotations

import collections
import json
import math
import re
import textwrap
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .. import quota
from ..config import Config, env
from ..llm import LLM
from ..media_tools import ffmpeg, probe
from ..schemas import HashtagPlan, SearchPhrases, Script, ShortPlan
from .assets import LABEL_FONT
from .ideas import _get

MAX_SECONDS, MIN_SECONDS = 59.0, 15.0
W, H = 1080, 1920


def span(plan: ShortPlan, timings: dict) -> tuple[float, float, int]:
    """(start, seconds, last line) of the clip: whole lines, cut back to fit a Short."""
    lines = timings["lines"]
    last = min(plan.end_line, len(lines) - 1)
    start = lines[plan.start_line]["start"]

    def end(i: int) -> float:
        return lines[i + 1]["start"] if i + 1 < len(lines) else timings["duration"]

    while last > plan.start_line and end(last) - start > MAX_SECONDS:
        last -= 1
    return start, round(min(end(last) - start, MAX_SECONDS), 3), last


def plan(cfg: Config, llm: LLM, script: Script, timings: dict) -> ShortPlan:
    """The best self-contained 30-55 seconds. The Spark is left out: the intro follows it, and the Short should
    make people want the full story, not spend its hook."""
    lines, first = script.lines(), len(script.sections[0].lines)
    prompt = (
        "Pick the best moment of this video for a YouTube Short: consecutive lines lasting 30-55 seconds that make "
        "sense with no other context, open with something surprising and end on a payoff or an open question. "
        "The first line is heard in the first second, so it must hook on its own: a surprising claim, number or "
        "question, never a setup or background line. "
        f"Channel principles for Shorts: {', '.join(cfg.niche['shorts'].get('principles', []))}: one question, one main "
        "discovery, standalone value, and never cut away context that changes what a scientific claim means. "
        "Give start_line, end_line and a title of at most 60 characters: curious, not misleading, no hashtags.\n\n"
        + "\n".join(f"Line {i} ({timings['lines'][i]['start']:.0f}s): {lines[i].narration}" for i in range(first, len(lines) - 1)))
    p = llm.parse(system="You cut YouTube Shorts for an evidence-based science channel.", prompt=prompt, schema=ShortPlan,
                  effort=cfg.settings["llm"]["judge_effort"],
                  fake=lambda: ShortPlan(start_line=first, end_line=len(lines) - 2, title=script.title[:60]))
    if not first <= p.start_line <= p.end_line < len(lines):
        raise ValueError(f"Short plan out of range: lines {p.start_line}-{p.end_line}")
    return p


def _banner(title: str, out: Path) -> None:
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(str(LABEL_FONT), 68)
    y = 230
    for row in textwrap.wrap(title, 24):
        d.text(((W - d.textlength(row, font=f)) / 2, y), row, font=f, fill=(255, 255, 255, 255),
               stroke_width=4, stroke_fill=(0, 0, 0, 255))
        y += 88
    img.save(out)


def make(cfg: Config, llm: LLM, script: Script, timings: dict, d: Path, hashtags: list[str]) -> dict:
    """Writes short.mp4: the whole 16:9 frame (so labels stay intact) over a blurred fill, with the title on top."""
    p = plan(cfg, llm, script, timings)
    start, seconds, last = span(p, timings)
    if seconds < MIN_SECONDS:
        raise ValueError(f"Short too short: {seconds:.0f} s")
    _banner(p.title, d / "short_title.png")
    ffmpeg("-ss", f"{start:.3f}", "-t", f"{seconds:.3f}", "-i", "final.mp4", "-i", "short_title.png", "-filter_complex",
           f"[0:v]split=2[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=24:2[bg];"
           f"[b]scale={W}:-2[fg];[bg][fg]overlay=0:(H-h)/2[m];[m][1:v]overlay=0:0,format=yuv420p[v]",
           # -t on the output too: newer ffmpeg lets the overlaid banner keep the picture running to the end of the file
           "-map", "[v]", "-map", "0:a", "-t", f"{seconds:.3f}", "-c:v", "libx264", "-crf", "20", "-c:a", "aac",
           "-movflags", "+faststart", "short.mp4", cwd=d)
    (d / "short_title.png").unlink()
    # Checked like any other output: a Short whose picture or sound isn't the planned length never reaches the upload.
    got = {s["codec_type"]: float(s.get("duration") or 0) for s in probe(d / "short.mp4")["streams"]}
    wrong = [f"{k} runs {got.get(k, 0):.1f} s" for k in ("video", "audio") if abs(got.get(k, 0) - seconds) > 1.0]
    if wrong or seconds > MAX_SECONDS:
        (d / "short.mp4").unlink(missing_ok=True)
        raise ValueError(f"Short rejected: planned {seconds:.1f} s, but " + ("; ".join(wrong) or f"that is over {MAX_SECONDS} s"))
    return {"file": "short.mp4", "title": p.title, "lines": [p.start_line, last], "seconds": seconds, "hashtags": hashtags}


def _measured(queries: list[str], duration: str) -> list[dict]:
    """Hashtags on the most-viewed videos of the last 30 days for these searches, strongest first.
    Quota: 100 units per search. YouTube has no trending-hashtag API, so this is what top videos use right now."""
    since = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    videos, weight = collections.Counter(), collections.Counter()
    for q in queries:
        hits = _get("search", part="id", q=q, type="video", order="viewCount", videoDuration=duration,
                    publishedAfter=since, maxResults=25, relevanceLanguage="en").get("items", [])
        ids = ",".join(h["id"]["videoId"] for h in hits)
        for v in _get("videos", part="snippet,statistics", id=ids).get("items", []) if ids else []:
            text = f"{v['snippet']['title']} {v['snippet'].get('description', '')}"
            views = int(v.get("statistics", {}).get("viewCount", 0))
            for tag in {t.lower() for t in re.findall(r"#(\w{2,40})", text)}:
                videos[tag] += 1
                weight[tag] += math.log10(views + 10)
    return [{"tag": t, "videos": videos[t]} for t, _ in weight.most_common(40)]


def hashtags(cfg: Config, llm: LLM, script: Script, d: Path) -> dict:
    """{"long": [...], "short": [...]}: separate sets, each chosen from measured use. Cached per video."""
    cache = d / "hashtags.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    if cfg.dry_run or not env("YOUTUBE_API_KEY"):
        return {"long": [], "short": ["Shorts"]}
    if quota.blocked_until():   # measured tags need the YouTube quota: none for now, and nothing cached, so a later
        return {"long": [], "short": ["Shorts"]}   # packaging round measures them once the quota is back
    effort = cfg.settings["llm"]["judge_effort"]
    phrases = llm.parse(system="You research YouTube topics.", schema=SearchPhrases, effort=effort, fake=lambda: SearchPhrases(queries=[]),
                        prompt=f"Give 3 short YouTube search phrases people use for this video's subject.\nTitle: {script.title}\n"
                               f"Summary: {' '.join(l.narration for l in script.sections[0].lines)}").queries[:3]
    try:
        data = {"long": _measured(phrases, "long"), "short": _measured(phrases, "short")}
    except quota.QuotaExhausted:   # used up in the middle: same as above, not cached
        return {"long": [], "short": ["Shorts"]}
    choice = llm.parse(
        system="You choose YouTube hashtags. Relevance comes first: a popular tag that doesn't describe the video misleads viewers.",
        schema=HashtagPlan, effort=effort, fake=lambda: HashtagPlan(long=[], short=[]),
        prompt="From each measured list below, pick the tags that truly describe this video: 3-5 for `long`, from the long-video "
               "list; 3-5 for `short`, from the Shorts list. The two sets must differ. Use only listed tags, without '#'.\n\n"
               f"Video: {script.title}\nMeasured: {json.dumps(data)}")
    allowed = {k: {t["tag"] for t in v} for k, v in data.items()}
    out = {"long": [t.lstrip("#").lower() for t in choice.long if t.lstrip("#").lower() in allowed["long"]][:5],
           "short": ["Shorts"] + [t.lstrip("#").lower() for t in choice.short if t.lstrip("#").lower() in allowed["short"]][:4]}
    cache.write_text(json.dumps(out | {"measured": data}, indent=1), encoding="utf-8")
    return out

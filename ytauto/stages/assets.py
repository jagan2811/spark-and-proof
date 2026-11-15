"""Stage 4c: one visual per shot (stock video clip, stock photo or a generated title card), plus on-screen label art."""
from __future__ import annotations

import collections
import functools
import hashlib
import json
import math
import re
import subprocess
import textwrap
import time
from pathlib import Path

import requests
from urllib.parse import quote
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from ..config import ROOT, Config, env
from ..llm import LLM
from ..media_tools import ffmpeg, probe, run
from ..schemas import (CandidateReview, ClipReview, ClipReviews, LabelStyle, LabelStyles, StockRescues,
                       StockSearch, StockSearchPlan)

FONTS = ROOT / "assets" / "fonts"   # Poppins (OFL) and Material Icons Outlined (Apache 2.0)
LABEL_FONT, ICON_FONT = FONTS / "Poppins-SemiBold.ttf", FONTS / "MaterialIconsOutlined-Regular.otf"
ACCENT = (255, 214, 10)
FONT_CANDIDATES = ["C:/Windows/Fonts/arialbd.ttf", "/System/Library/Fonts/Helvetica.ttc",
                   "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
MAX_CLIP_USES = 2          # a stock clip may appear at most twice in one video (a take running on doesn't count);
                           # a photo only once (a line's own photo can still hold across its shots)
AI_MIN_RATE = 0.45         # slowest an AI clip is played to fill a long line
MAX_HOLD_S = 8.0          # a take may run on (or its last frame hold) this long for lines with no footage; then b-roll
PER_PAGE = 20              # results per stock search: enough candidates left after review and exclusions
MIN_APPROVED = 3           # a visual note with fewer reviewed-good results than this gets rescue searches
WIKIMEDIA_GAP_S = 2.0   # seconds between file downloads from Wikimedia (it answers bursts with 429)
_last_hit: dict[str, float] = {}
_paused_hosts: dict[str, float] = {}   # host -> time its downloads resume
HOST_PAUSE_S = 10 * 60


NET_OUTAGE_WAIT_S = 15 * 60   # a dropped connection (DNS failure, Wi-Fi blip) is waited out this long


def _get_waiting_out_outage(url: str, params: dict, headers: dict) -> requests.Response:
    """requests.get that retries while the network is down instead of failing the video."""
    deadline = time.time() + NET_OUTAGE_WAIT_S
    while True:
        try:
            return requests.get(url, params=params, headers=headers, timeout=30)
        except (requests.ConnectionError, requests.Timeout):
            if time.time() > deadline:
                raise
            time.sleep(30)


class DownloadError(Exception):
    """A stock file that couldn't be downloaded; the result is skipped, not the video."""


class RateLimited(DownloadError):
    """Only throttling stopped the download: skipped now, tried again later."""


AI_CREDIT = "AI-generated video clips made with Veo on Google Flow: flow.google.com"
MAX_RATE_WAIT_S = 20 * 60   # Pexels allows 200 searches/hour; wait out a short reset, fail on a long one
# Words too generic to show a result is about the query ("clock ticking close up" must match "clock", not "close up").
STOPWORDS = {"the", "and", "with", "for", "from", "into", "over", "under", "close", "shot", "view", "slow", "motion",
             "footage", "video", "background", "image", "photo", "scene", "showing", "time", "lapse", "aerial"}
# Clips meant for compositing, not for showing as-is.
UNUSABLE = ("green screen", "greenscreen", "chroma", "transparent background", "alpha channel", "isolated",
            "ai generated", "cartoon", "illustration", "vector", "clipart", "clip art")   # an evidence channel shows real things


def font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def load_image(path: Path) -> Image.Image:
    """The image fully read and its file closed: Windows won't let the next render round overwrite an open file."""
    with Image.open(path) as img:
        img.load()
        return img.copy()


def cover(img: Image.Image, w: int, h: int) -> Image.Image:
    """Scale and centre-crop to exactly w x h."""
    scale = max(w / img.width, h / img.height)
    img = img.convert("RGB").resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
    left, top = (img.width - w) // 2, (img.height - h) // 2
    return img.crop((left, top, left + w, top + h))


EXCLUDED: set[str] = set()   # results a human ruled out (assets.exclude in settings.yaml), filled by stock_source


def result_key(item: dict) -> str:
    """A stock video's id, or a photo's page URL."""
    return str(item.get("id") or item.get("page", ""))


def excluded(item: dict) -> bool:
    """An exclude entry is a video id (exact) or a piece of a photo's page URL (blocks a whole photo series)."""
    key = result_key(item)
    return any(x == key or (not x.isdigit() and x in key) for x in EXCLUDED)


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", text.lower()) if len(w) > 2 and w not in STOPWORDS}


def relevance(query: str, text: str) -> int:
    """How many of the query's content words the result's tags/description contain (loose plural/stem match)."""
    have = _words(text)
    return sum(any(h.startswith(q[:5]) or (len(h) >= 4 and q.startswith(h)) for h in have) for q in _words(query))


def ranked(query: str, items: list[dict], must: str = "") -> list[dict]:
    """Drops compositing clips and off-topic results; best tag match first, else the API's order.

    A result must match at least half the query's content words, and the `must` (subject) word if given:
    "red fire water tank" must not return a campfire just because both say "fire"."""
    items = [i for i in items if not any(u in i.get("text", "").lower() for u in UNUSABLE)
             and not excluded(i)]
    words = _words(query)
    if not words:
        return items
    need = math.ceil(len(words) / 2)
    scored = [(relevance(query, i.get("text", "")), i) for i in items]
    documentary = ("NASA", "Wikimedia Commons")   # at equal relevance, real research footage first
    return [i for s, i in sorted(scored, key=lambda p: (-p[0], p[1].get("src") not in documentary))
            if s >= need and (not _words(must) or relevance(must, i.get("text", "")))]


def _licence(item: dict) -> str:
    return f" ({item['licence']})" if item.get("licence") else ""


def broll_key(topic: str) -> str:
    return f"General footage for a video about: {topic}"


def search_plan(cfg: Config, llm: LLM, visuals: list[str], topic: str = "") -> dict[str, StockSearch]:
    """One LLM call turning the script's visual notes ("pumps in plant room") into searches stock libraries
    can answer ("water pump", must "pump"). Visuals the plan misses fall back to searching the note itself.
    With a topic, the plan also holds general b-roll searches under broll_key(topic)."""
    prompt = (
        "For each visual note below, write a stock-footage search (Pixabay/Pexels). Those libraries tag clips with "
        "concrete, filmable nouns, so:\n"
        "- query: 1-3 words naming the main thing you'd film, e.g. 'water pump', 'fire sprinkler', 'skyscraper'. "
        "No colours or style words ('red', 'blurred', 'cinematic'), and never 'animation', 'diagram', 'cutaway' or "
        "'infographic': stock has no custom diagrams, so pick a real object or scene that shows the idea.\n"
        "- alt: a broader 1-2 word search for the same subject, used if the first finds nothing.\n"
        "- must: the one subject word from query that a matching clip's tags must contain.\n"
        "- extra: the same searches also run on NASA and Wikimedia Commons, which hold real research footage "
        "(ROV dives, named species, spacecraft, research ships) that general stock lacks. When the note names a "
        "specific species, vehicle, place or phenomenon, give 1-2 searches by its proper or scientific name, e.g. "
        "'Bathynomus giganteus', 'Osedax', 'whale fall', 'Okeanos Explorer ROV'; else leave it empty.\n"
        "Return one entry per note, in the same order, with `visual` copied exactly.\n"
        + (f"Also give `broll`: 6 searches (1-3 words each) for general footage of this video's subject and setting "
           f"that would suit almost any line of it, e.g. the landmark itself, its city, the systems it is about.\n"
           f"Video: {topic}\n" if topic else "")
        + "\n" + "\n".join(f"- {v}" for v in visuals)
    )
    plan = llm.parse(system="You find stock footage for an educational science channel.", prompt=prompt,
                     schema=StockSearchPlan, effort=cfg.settings["llm"]["judge_effort"],
                     fake=lambda: StockSearchPlan(searches=[StockSearch(visual=v, query=v, alt=v, must="") for v in visuals]))
    by_text = {s.visual.strip().lower(): s for s in plan.searches}
    same_order = len(plan.searches) == len(visuals)
    out = {v: by_text.get(v.strip().lower()) or (plan.searches[i] if same_order else StockSearch(visual=v, query=v, alt=v, must=""))
           for i, v in enumerate(visuals)}
    broll = [q for q in plan.broll if q.strip()][:6]
    if topic and broll:
        out[broll_key(topic)] = StockSearch(visual=broll_key(topic), query=broll[0], alt=broll[min(1, len(broll) - 1)],
                                            must="", extra=broll[2:])
    return out


def rescue_searches(cfg: Config, llm: LLM, visuals: list[str], plan: dict[str, StockSearch]) -> None:
    """For visual notes whose searches found nothing usable: three different searches each, added as `extra`."""
    if not visuals:
        return
    prompt = (
        "These visual notes from a science video found too little usable stock footage with the searches shown. For each, "
        "give 3 different searches (1-3 concrete words each) a stock library can answer: another angle on the same "
        "subject, a closely related real object or place, or a fitting real-world metaphor. No diagrams, animation "
        "or illustration. Copy each `visual` exactly.\n\n"
        + "\n".join(f"- {v} (tried: {'; '.join([plan[v].query, plan[v].alt, *plan[v].extra])})" for v in visuals))
    result = llm.parse(system="You find stock footage for an educational science channel.", prompt=prompt,
                       schema=StockRescues, effort=cfg.settings["llm"]["judge_effort"],
                       fake=lambda: StockRescues(rescues=[]))
    names = {v.strip().lower(): v for v in visuals}
    for r in result.rescues:
        if (v := names.get(r.visual.strip().lower())):
            new = [q for q in r.queries if q.strip() and q not in plan[v].extra][:3]
            plan[v] = plan[v].model_copy(update={"extra": plan[v].extra + new})




REVIEW_BATCH = 30   # visuals per LLM call, so each prompt stays a few thousand tokens
VET_COLS, VET_ROWS, VET_SHEETS_PER_CALL, VET_PER_VISUAL = 5, 4, 4, 8


def _candidates(source: StockSource, p: StockSearch) -> list[dict]:
    """The results worth reviewing for one visual note, best first, without duplicates."""
    seen, cands = set(), []
    # Extras are different subjects (another angle, a related object), so they don't need the must-word.
    searches = [("videos", p.query, 8, p.must), ("videos", p.alt, 5, p.must), ("photos", p.query, 5, p.must),
                ("photos", p.alt, 3, p.must), *[(kind, q, 4, "") for q in p.extra for kind in ("videos", "photos")]]
    searches = [s for s in searches if getattr(source, "use_photos", True) or s[0] == "videos"]
    for kind, q, n, must in searches:
        for item in ranked(q, source._search(kind, q), must)[:n]:
            if result_key(item) not in seen:
                seen.add(result_key(item))
                cands.append(item)
    return cands


def vet_candidates(cfg: Config, llm: LLM, source: StockSource, plan: dict[str, StockSearch],
                   reviewed: dict[str, set[str]], work: Path) -> int:
    """Claude looks at the preview image of every tag-approved result and drops the ones that don't fit
    (tags can't show a hose that isn't spraying, a studio cut-out, or a crop that hides the subject).
    Removes them from `reviewed`; returns how many were dropped."""
    from .review import REVIEW_RULES_SHORT   # the same standards as the finished-video review
    work.mkdir(parents=True, exist_ok=True)
    tiles, notes = [], {}
    visuals = [v for v in plan if reviewed.get(v)]
    for vi, v in enumerate(visuals):
        notes[vi] = v
        items = [c for c in _candidates(source, plan[v]) if result_key(c) in reviewed[v] and c.get("preview")]
        for ci, item in enumerate(items[:VET_PER_VISUAL]):
            try:
                path = source._download(item["preview"], f"{source.name.lower()}_preview_{hashlib.md5(item['preview'].encode()).hexdigest()[:12]}.jpg")
                tiles.append((f"{vi}.{ci}", cover(load_image(path), 320, 180), v, result_key(item)))
            except Exception:   # a missing preview just isn't vetted visually
                continue
    per_sheet = VET_COLS * VET_ROWS
    sheets = []
    f = font(18)
    for n in range(0, len(tiles), per_sheet):
        chunk = tiles[n:n + per_sheet]
        sheet = Image.new("RGB", (VET_COLS * 320, VET_ROWS * 210), (16, 16, 18))
        d = ImageDraw.Draw(sheet)
        for k, (code, img, _, _) in enumerate(chunk):
            x, y = (k % VET_COLS) * 320, (k // VET_COLS) * 210
            sheet.paste(cover(img, 320, 180), (x, y))
            d.text((x + 6, y + 184), f"#{code}", font=f, fill=(255, 214, 10))
        path = work / f"vet_{n // per_sheet:03d}.jpg"
        sheet.save(path, quality=85)
        sheets.append((path, chunk))
    dropped = 0
    for b in range(0, len(sheets), VET_SHEETS_PER_CALL):
        batch = sheets[b:b + VET_SHEETS_PER_CALL]
        codes = {code: (v, key) for _, chunk in batch for code, _, v, key in chunk}
        shown = sorted({int(c.split(".")[0]) for c in codes})
        prompt = (
            "Each image is a contact sheet of stock footage candidates. A tile's code #V.C means candidate C for "
            "visual note V. The notes are listed below. Reject a candidate only if it should not be used for its "
            "note:\n" + REVIEW_RULES_SHORT + "\n- weak: on topic but clearly misses the note's point (e.g. an idle "
            "hose for 'burst hose spraying', a crop that hides the height a line is about)\n\n"
            "Visual notes:\n" + "\n".join(f"#{vi}: {notes[vi]}" for vi in shown))
        result = llm.parse(system="You vet stock footage for an educational science channel.", prompt=prompt,
                           schema=CandidateReview, effort=cfg.settings["llm"]["judge_effort"],
                           images=[p for p, _ in batch], fake=lambda: CandidateReview(rejects=[]))
        for r in result.rejects:
            if (hit := codes.get(r.code.strip().lstrip("#"))) and hit[1] in reviewed.get(hit[0], set()):
                reviewed[hit[0]].discard(hit[1])
                dropped += 1
    return dropped


def review_candidates(cfg: Config, llm: LLM, source: StockSource, plan: dict[str, StockSearch]) -> dict[str, set[str]]:
    """visual -> keys of the stock results whose tags really show it. Tag overlap alone lets through a cat video
    tagged "shower" or an aquarium tagged "tank"; the LLM reads each candidate's tags in context.
    Visuals the review skips are left unfiltered."""
    lists = {visual: _candidates(source, p) for visual, p in plan.items()}
    todo = [v for v, c in lists.items() if c]
    allowed: dict[str, set[str]] = {}
    for b in range(0, len(todo), REVIEW_BATCH):
        batch = todo[b:b + REVIEW_BATCH]
        prompt = (
            "Each visual note below comes with numbered stock results, described only by their tags. For each note, "
            "keep the results whose tags show the note's actual subject in a fitting context. Reject look-alike "
            "words: for a building's water tank, a fish tank or aquarium does not fit; for 'shower head', a cat video "
            "tagged 'rain, shower' does not fit; for 'water towers', the Eiffel Tower does not fit. The first tag is "
            "the main subject: reject a result whose first tag is unrelated to the note ('jellyfish, tank' is a "
            "jellyfish clip). Reject people-focused glamour shots, cartoons, illustrations and 3D characters, and "
            "office or computer scenes unless the note asks for one. Keeping none is fine. Copy each `visual` exactly.\n\n"
            + "\n\n".join(f"Visual: {v}\n" + "\n".join(f"  {n}. {c.get('text', '')[:140]}" for n, c in enumerate(lists[v], 1))
                          for v in batch))
        result = llm.parse(system="You check stock footage for an educational science channel.", prompt=prompt,
                           schema=ClipReviews, effort=cfg.settings["llm"]["judge_effort"],
                           fake=lambda: ClipReviews(reviews=[ClipReview(visual=v, keep=list(range(1, len(lists[v]) + 1)))
                                                             for v in batch]))
        names = {v.strip().lower(): v for v in batch}
        for r in result.reviews:
            if (v := names.get(r.visual.strip().lower())):
                allowed[v] = {result_key(lists[v][n - 1]) for n in r.keep if 1 <= n <= len(lists[v])}
    return allowed


def is_cutout(img: Image.Image) -> bool:
    """A product cut-out, not a scene: a transparent background (which turns into garbage when flattened)
    or a frame edge that is almost all plain white."""
    if "A" in img.getbands() or "transparency" in img.info:
        alpha = img.convert("RGBA").getchannel("A").resize((64, 36))
        if sum(alpha.histogram()[:250]) > 0.02 * 64 * 36:
            return True
    small = img.convert("RGB").resize((64, 36))
    border = [small.getpixel((x, y)) for x in range(64) for y in range(36) if x in (0, 1, 62, 63) or y in (0, 1, 34, 35)]
    return sum(1 for p in border if min(p) > 232) > 0.85 * len(border)


def content_crop(path: str, start: float, seconds: float) -> str | None:
    """A crop=w:h:x:y filter for black bars baked into the source, if the bars are symmetric.

    Asymmetric "bars" are usually a dark sky or floor, which must stay."""
    proc = run(["ffmpeg", "-hide_banner", "-ss", str(start), "-t", str(min(seconds, 3)), "-i", path,
                "-vf", "cropdetect=limit=24:round=2:reset=0", "-f", "null", "-"])
    found = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", proc.stderr)
    size = re.search(r"Video:.*?(\d{3,5})x(\d{3,5})", proc.stderr)
    if not found or not size:
        return None
    (w, h, x, y), (fw, fh) = map(int, found[-1]), map(int, size.groups())
    # Each axis on its own: side bars over dark ground are still side bars.
    w, x = (w, x) if abs(x - (fw - w - x)) <= 4 else (fw, 0)
    h, y = (h, y) if abs(y - (fh - h - y)) <= 4 else (fh, 0)
    if w * h > 0.97 * fw * fh or w * h < 0.4 * fw * fh:
        return None
    return f"crop={w}:{h}:{x}:{y}"


def is_chroma_key(path: str, at: float) -> bool:
    """True for green/blue-screen clips (made for compositing): over a third of the frame is flat key colour."""
    try:   # one frame: seconds normally; a stuck download is treated like an unreadable clip
        proc = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", str(at), "-i", path, "-frames:v", "1",
                               "-vf", "scale=64:36", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=300)
    except subprocess.TimeoutExpired:
        return False
    px = proc.stdout
    if proc.returncode != 0 or not px:
        return False
    key = sum(1 for i in range(0, len(px) - 2, 3)
              if (px[i + 1] > 150 and px[i] < 110 and px[i + 2] < 110) or (px[i + 2] > 150 and px[i] < 60 and px[i + 1] < 110))
    return key > len(px) / 3 / 3


class StockSource:
    """Landscape stock videos and photos, free for commercial use. Keeps credits for the description.

    Subclasses only search and normalise results to
      videos: {"id", "duration", "page", "user", "text", "files": [{"width", "height", "link"}]}
      photos: {"image", "page", "user", "text"}
    where "text" is the result's tags/description, used to rank results against the query.
    Searches are cached on disk for SEARCH_TTL_S and clips are kept, so a retried render costs no quota."""

    name = ""
    key_env = ""        # empty: the library needs no key
    SEARCH_TTL_S = 24 * 3600
    use_photos = True   # assets.prefer: video_only turns stock photos off for shots
    HEADERS = {"User-Agent": "SparkAndProof/1.0 (educational YouTube channel; stock footage search)"}

    def __init__(self, cache_dir: Path, target_height: int):
        self.key = env(self.key_env, required=True) if self.key_env else ""
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.target_height = target_height
        self.index_path = cache_dir / f"{self.name.lower()}_searches.json"
        self.searches: dict[str, dict] = (json.loads(self.index_path.read_text(encoding="utf-8"))
                                          if self.index_path.exists() else {})
        self.used: collections.Counter = collections.Counter()   # clip id -> times picked in this video
        self.rejected: set = set()   # green-screen clips and cut-out photos found after download
        self.credits: set[str] = set()
        self.registry: dict[str, dict] = {}   # result key -> where it came from, for the licence gate

    def _fetch(self, kind: str, query: str) -> list[dict]:
        raise NotImplementedError

    def _get(self, url: str, params: dict, headers: dict | None = None) -> dict:
        """GET JSON, waiting out a short rate-limit window (X-RateLimit-Reset is seconds or a timestamp)."""
        for _ in range(2):
            r = _get_waiting_out_outage(url, params, {**self.HEADERS, **(headers or {})})
            if r.status_code != 429:
                break
            reset = float(r.headers.get("X-RateLimit-Reset", 60))
            wait = reset - time.time() if reset > 1e9 else reset
            if wait > MAX_RATE_WAIT_S:
                raise RuntimeError(f"{self.name} rate limit reached; retry in {wait / 60:.0f} min")
            time.sleep(max(wait, 1) + 1)
        r.raise_for_status()
        return r.json()

    def _search(self, kind: str, query: str) -> list[dict]:
        key = f"{kind}:{query.lower().strip()}:{PER_PAGE}:preview"   # results carry a preview image for vetting
        hit = self.searches.get(key)
        if not hit or time.time() - hit["t"] > self.SEARCH_TTL_S:
            items = [{**i, "src": self.name} for i in self._fetch(kind, query)]   # which library, for files and credits
            hit = self.searches[key] = {"t": time.time(), "items": items}
            self.index_path.write_text(json.dumps(self.searches), encoding="utf-8")
        return hit["items"]

    def _best_file(self, video: dict) -> dict | None:
        """The landscape rendition closest to the render height, preferring not to download 4K."""
        files = [f for f in video["files"] if f["link"] and (f["height"] or 0) >= 720 and (f["width"] or 0) > f["height"]]
        if not files:
            return None
        return min(files, key=lambda f: (f["height"] > self.target_height, abs(f["height"] - self.target_height)))

    def video(self, query: str, seconds: float, variant: int, must: str = "", allowed: set[str] | None = None) -> dict | None:
        """A clip at least `seconds` long: {"path", "start"}. Prefers clips this video hasn't used yet.
        `allowed` (from review_candidates) limits it to results reviewed as on-topic."""
        candidates = [(v, f) for v in ranked(query, self._search("videos", query), must)
                      if (allowed is None or result_key(v) in allowed)
                      and (v["duration"] is None or v["duration"] >= seconds + 1) and v["id"] not in self.rejected
                      and self.used[v["id"]] < MAX_CLIP_USES and (f := self._best_file(v))]
        fresh = [c for c in candidates if not self.used[c[0]["id"]]]
        k = variant % len(candidates) if candidates else 0
        for video, file in fresh or candidates[k:] + candidates[:k]:
            src = video.get("src", self.name)
            ext = ".webm" if file["link"].lower().endswith(".webm") else ".mp4"
            try:
                path = self._download(file["link"], f"{src.lower()}_{_safe(video['id'])}_{file['height']}{ext}")
            except DownloadError as e:
                if not isinstance(e, RateLimited):
                    self.rejected.add(video["id"])
                continue
            if video["duration"] is None:   # NASA/Commons don't report size or length: check the file itself
                info = _video_info(path)
                if not info or info[1] < 720 or info[0] <= info[1] or info[2] < seconds + 1:
                    self.rejected.add(video["id"])
                    continue
                video = {**video, "duration": info[2]}
            start = round(min(1.0, video["duration"] - seconds - 0.5), 2)
            if is_chroma_key(str(path), start):
                self.rejected.add(video["id"])
                continue
            self.used[video["id"]] += 1
            self.credits.add(f"Video by {video['user']} on {src}{_licence(video)}: {video['page']}")
            self.registry[result_key(video)] = {"kind": "video", "provider": src, "page": video.get("page", ""),
                                                "user": video.get("user", ""), "licence": video.get("licence", ""),
                                                "file": Path(path).name, "credit": f"Video by {video['user']} on {src}"}
            return {"path": str(path), "start": start, "crop": content_crop(str(path), start, seconds),
                    "length": video["duration"], "key": result_key(video)}
        return None

    def photo(self, query: str, variant: int, must: str = "", allowed: set[str] | None = None) -> Image.Image | None:
        if not self.use_photos:
            return None
        photos = [p for p in ranked(query, self._search("photos", query), must)
                  if (allowed is None or result_key(p) in allowed) and not self.used[result_key(p)]]   # a still repeats visibly
        if not photos:
            return None
        k = variant % len(photos)
        for photo in photos[k:] + photos[:k]:
            if result_key(photo) in self.rejected:
                continue
            src = photo.get("src", self.name)
            try:
                path = self.photo_file(photo)
            except DownloadError as e:
                if not isinstance(e, RateLimited):
                    self.rejected.add(result_key(photo))
                continue
            with Image.open(path) as img:
                img.load()
            if is_cutout(img):
                self.rejected.add(result_key(photo))
                continue
            self.credits.add(f"Photo by {photo['user']} on {src}{_licence(photo)}: {photo['page']}")
            self.registry[result_key(photo)] = {"kind": "photo", "provider": src, "page": photo.get("page", ""),
                                                "user": photo.get("user", ""), "licence": photo.get("licence", ""),
                                                "file": Path(path).name, "credit": f"Photo by {photo['user']} on {src}"}
            self.used[result_key(photo)] += 1
            img.info["stock_key"] = result_key(photo)   # lets make_shots tell a repeated still from a new one
            return img
        return None

    def photo_file(self, photo: dict) -> Path:
        """A result's photo in the cache: the light rendition, else the original (a rendition wider than the
        original is refused)."""
        name = f"{photo.get('src', self.name).lower()}_photo_{hashlib.md5(photo['page'].encode()).hexdigest()[:12]}.jpg"
        try:
            return self._download(photo["image"], name)
        except DownloadError as e:
            if isinstance(e, RateLimited) or not photo.get("original") or photo["original"] == photo["image"]:
                raise
            return self._download(photo["original"], name)

    def _download(self, url: str, name: str) -> Path:
        """Into the cache (kept, so a re-render downloads nothing). Wikimedia's servers throttle bursts, so
        downloads from them are spaced out and refusals (429) are waited out with growing pauses, about 4 minutes
        in all; a host that still refuses is paused for HOST_PAUSE_S, not for the whole run, since Wikimedia is
        where the real research footage is. Raises DownloadError when the file can't be fetched (RateLimited when
        only throttling stopped it, so the result isn't rejected and a later round tries again)."""
        path = self.cache_dir / name
        if path.exists():
            return path
        part = path.with_suffix(".part")
        host = url.split("/")[2] if "://" in url else ""
        if _paused_hosts.get(host, 0) > time.time():
            raise RateLimited(f"{host} is rate-limiting; paused")
        waits = [10, 30, 60, 120]
        for attempt in range(len(waits) + 1):
            if host.endswith("wikimedia.org"):
                time.sleep(max(0.0, _last_hit.get(host, 0) + WIKIMEDIA_GAP_S - time.time()))
                _last_hit[host] = time.time()
            try:
                with requests.get(url, stream=True, timeout=60, headers=self.HEADERS) as r:
                    if r.status_code in (429, 503):
                        if attempt < len(waits):
                            retry = r.headers.get("Retry-After", "")
                            time.sleep(max(float(retry) if retry.isdigit() else 0, waits[attempt]))
                        continue
                    r.raise_for_status()
                    with open(part, "wb") as out:
                        for chunk in r.iter_content(1 << 20):
                            out.write(chunk)
                break
            except requests.RequestException as e:
                status = getattr(e.response, "status_code", 0) or 0
                if attempt >= 2 or 400 <= status < 500:   # a refused request (e.g. 400) won't change on retry
                    raise DownloadError(f"{url}: {e}") from e
                time.sleep(5)
        else:
            _paused_hosts[host] = time.time() + HOST_PAUSE_S
            print(f"{host} is rate-limiting downloads; pausing it for {HOST_PAUSE_S // 60} min", flush=True)
            raise RateLimited(f"{host} is rate-limiting; paused")
        part.replace(path)
        return path


class PixabaySource(StockSource):
    """pixabay.com/api: free key, 100 requests/minute, results must be cached 24h (done in _search)."""

    name, key_env = "Pixabay", "PIXABAY_API_KEY"

    def _fetch(self, kind: str, query: str) -> list[dict]:
        common = {"key": self.key, "q": query[:100], "safesearch": "true", "per_page": PER_PAGE}
        if kind == "videos":
            hits = self._get("https://pixabay.com/api/videos/", {**common, "min_width": 1280}).get("hits", [])
            return [{"id": h["id"], "duration": h["duration"], "page": h["pageURL"], "user": h["user"], "text": h.get("tags", ""),
                     "preview": h["videos"].get("medium", {}).get("thumbnail") or h["videos"].get("small", {}).get("thumbnail", ""),
                     "files": [{"width": f.get("width") or 0, "height": f.get("height") or 0, "link": f.get("url", "")}
                               for f in h["videos"].values()]} for h in hits]
        hits = self._get("https://pixabay.com/api/", {**common, "image_type": "photo", "orientation": "horizontal"}).get("hits", [])
        return [{"image": h["largeImageURL"], "page": h["pageURL"], "user": h["user"], "text": h.get("tags", ""),
                 "preview": h.get("webformatURL", "")} for h in hits]


class PexelsSource(StockSource):
    """pexels.com/api: 200 requests/hour. (New key issuance was paused in Oct 2026.)"""

    name, key_env = "Pexels", "PEXELS_API_KEY"

    def _fetch(self, kind: str, query: str) -> list[dict]:
        headers = {"Authorization": self.key}
        params = {"query": query, "orientation": "landscape", "per_page": PER_PAGE}
        if kind == "videos":
            hits = self._get("https://api.pexels.com/videos/search", {**params, "size": "medium"}, headers).get("videos", [])
            # Pexels has no tags on videos; the page URL slug describes the clip ("/video/satellite-orbiting-earth-123/").
            return [{"id": v["id"], "duration": v["duration"], "page": v["url"], "user": v["user"]["name"], "preview": v.get("image", ""),
                     "text": " ".join([v["url"], *map(str, v.get("tags") or [])]),
                     "files": [{"width": f.get("width") or 0, "height": f.get("height") or 0, "link": f["link"]}
                               for f in v["video_files"] if f.get("file_type") == "video/mp4"]} for v in hits]
        hits = self._get("https://api.pexels.com/v1/search", params, headers).get("photos", [])
        return [{"image": p["src"]["large2x"], "page": p["url"], "user": p["photographer"], "preview": p["src"].get("medium", ""),
                 "text": f"{p.get('alt') or ''} {p['url']}"} for p in hits]


def _safe(item_id) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(item_id))


def _video_info(path: Path) -> tuple[int, int, float] | None:
    """(width, height, seconds) of a downloaded clip, or None if it isn't a readable video."""
    try:
        info = probe(path)
        v = next(s for s in info["streams"] if s["codec_type"] == "video")
        return int(v["width"]), int(v["height"]), float(info["format"]["duration"])
    except Exception:
        return None


def _strip_html(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text or "")).strip()


class NasaSource(StockSource):
    """images.nasa.gov: NASA's image and video library, free and generally public domain (no key). Real
    engineering, space, Earth and lab footage. Items flagged as copyrighted are skipped."""

    name = "NASA"
    VIDEO_LOOKUPS = 6   # a video's file list costs one extra request: only for the top results

    def _fetch(self, kind: str, query: str) -> list[dict]:
        media = "video" if kind == "videos" else "image"
        data = self._get("https://images-api.nasa.gov/search", {"q": query[:100], "media_type": media, "page_size": PER_PAGE})
        out = []
        for item in data.get("collection", {}).get("items", []):
            d = (item.get("data") or [{}])[0]
            text = " ".join([d.get("title", ""), ", ".join(d.get("keywords") or []), _strip_html(d.get("description", ""))[:200]])
            if not d.get("nasa_id") or re.search(r"©|copyright", text, re.I):
                continue
            preview = next((l["href"] for l in item.get("links") or [] if l.get("render") == "image"), "")
            page = f"https://images.nasa.gov/details/{quote(d['nasa_id'])}"
            base = {"page": page, "user": d.get("center") or "NASA", "text": text, "preview": preview}
            if media == "image":
                if preview:
                    out.append({**base, "image": re.sub(r"~(thumb|small|medium)\.jpg$", "~large.jpg", preview)})
            elif len(out) < self.VIDEO_LOOKUPS:
                files = [u for u in self._get(item["href"], {}) if isinstance(u, str) and u.lower().endswith(".mp4")]
                link = next((u for tag in ("~large.mp4", "~orig.mp4", "~medium.mp4") for u in files if u.endswith(tag)), "")
                if link:   # size and length unknown until downloaded (video() checks them)
                    out.append({**base, "id": f"nasa_{d['nasa_id']}", "duration": None,
                                "files": [{"width": 1920, "height": 1080, "link": link.replace("http://", "https://")}]})
        return out


class CommonsSource(StockSource):
    """commons.wikimedia.org: public-domain, CC0 and CC BY files (CC BY is credited in the description like any
    stock file; share-alike licences are left out). This is where real research footage lives (NOAA ROV dives,
    named species), which general stock libraries rarely have. Photos come as 1920 px renditions: lighter than
    the originals and less likely to be rate-limited."""

    name = "Wikimedia Commons"
    MAX_BYTES = 200 * 1024 * 1024
    FREE = re.compile(r"^(public domain|cc0|pd\b|pd-|cc by \d)", re.I)
    PHOTO_WIDTH = 1920

    def _fetch(self, kind: str, query: str) -> list[dict]:
        filetype = "video" if kind == "videos" else "bitmap"
        data = self._get("https://commons.wikimedia.org/w/api.php", {
            "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6, "gsrlimit": PER_PAGE,
            "gsrsearch": f"{query[:100]} filetype:{filetype}", "prop": "imageinfo",
            "iiprop": "url|size|extmetadata|mime", "iiurlwidth": 640})
        out = []
        for page in (data.get("query", {}).get("pages") or {}).values():
            info = (page.get("imageinfo") or [{}])[0]
            meta = info.get("extmetadata") or {}
            licence = (meta.get("LicenseShortName") or {}).get("value", "")
            w, h = info.get("width") or 0, info.get("height") or 0
            if not self.FREE.match(licence) or w <= h or h < 720 or (info.get("size") or 0) > self.MAX_BYTES:
                continue
            title = page.get("title", "").removeprefix("File:").rsplit(".", 1)[0]
            text = " ".join([title, _strip_html((meta.get("Categories") or {}).get("value", "")).replace("|", ", "),
                             _strip_html((meta.get("ImageDescription") or {}).get("value", ""))[:200]])
            base = {"page": info.get("descriptionurl", ""), "text": text, "preview": info.get("thumburl", ""),
                    "user": textwrap.shorten(_strip_html((meta.get("Artist") or {}).get("value", "")) or "unknown", 40)}
            base["licence"] = licence
            if kind == "videos":
                out.append({**base, "id": f"commons_{page['pageid']}", "duration": None,
                            "files": [{"width": w, "height": h, "link": info.get("url", "")}]})
            elif info.get("mime") in ("image/jpeg", "image/png"):
                thumb = info.get("thumburl", "")
                # Commons rounds thumbnail widths to its own steps (640 is served as 960), so match any width.
                image = (re.sub(r"/\d+px-", f"/{self.PHOTO_WIDTH}px-", thumb, count=1)
                         if w > self.PHOTO_WIDTH and re.search(r"/\d+px-", thumb) else info.get("url", ""))
                out.append({**base, "image": image, "original": info.get("url", ""), "licence": licence})
        return out


class MultiSource(StockSource):
    """Several libraries searched as one: the main library's results first, then the extras'."""

    def __init__(self, sources: list[StockSource], cache_dir: Path, target_height: int):
        self.sources = sources
        self.name = sources[0].name
        super().__init__(cache_dir, target_height)

    def _search(self, kind: str, query: str) -> list[dict]:
        items = []
        for s in self.sources:
            try:
                items += s._search(kind, query)
            except requests.RequestException:   # an extra library being down shouldn't stop the video
                if s is self.sources[0]:
                    raise
        return items


SOURCES = {"pixabay": PixabaySource, "pexels": PexelsSource}
EXTRA_SOURCES = {"nasa": NasaSource, "commons": CommonsSource}


def title_card(text: str, w: int, h: int) -> Image.Image:
    """Fallback visual: a dark gradient card with the shot's query as a caption."""
    seed = int(hashlib.md5(text.encode()).hexdigest()[:6], 16)
    base = ((seed >> 16) % 60 + 20, (seed >> 8) % 60 + 30, seed % 80 + 60)
    img = Image.new("RGB", (w, h))
    draw = ImageDraw.Draw(img)
    for y in range(h):
        k = y / h
        draw.line([(0, y), (w, y)], fill=tuple(int(c * (1 - 0.6 * k)) for c in base))
    f = font(h // 14)
    wrapped = textwrap.fill(text.title(), 28)
    box = draw.multiline_textbbox((0, 0), wrapped, font=f, align="center")
    draw.multiline_text(((w - box[2]) / 2, (h - box[3]) / 2), wrapped, font=f, fill=(235, 235, 240), align="center")
    return img


@functools.lru_cache(maxsize=1)
def icon_codepoints() -> dict[str, str]:
    path = ICON_FONT.with_suffix(".codepoints")
    if not path.exists():
        return {}
    pairs = (line.split() for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
    return {name: chr(int(code, 16)) for name, code in pairs}


def default_style(label: str) -> LabelStyle:
    """Without an LLM: highlight the first token with a digit (the number is usually the point), else nothing."""
    number = next((t for t in label.split() if any(c.isdigit() for c in t)), "")
    return LabelStyle(label=label, icon="lightbulb", highlight=number)


def label_styles(cfg: Config, llm: LLM | None, labels: list[str]) -> dict[str, LabelStyle]:
    """An icon and a highlighted word for every on-screen label, in one LLM call."""
    if not labels:
        return {}
    if llm is None:
        return {l: default_style(l) for l in labels}
    prompt = (
        "For each on-screen label from an educational science video, choose:\n"
        "- icon: one Material Icons name that matches its meaning, e.g. shower, water_drop, speed, apartment, "
        "plumbing, local_fire_department, compress, height, bolt, science, history_edu, thermostat, straighten, "
        "layers, arrow_upward, warning, lightbulb, eco, forest, public, timer, functions, construction.\n"
        "- highlight: the 1-3 words of the label to show in the accent colour (the number or the key word), copied "
        "exactly from the label.\n"
        "Return one entry per label with `label` copied exactly.\n\n" + "\n".join(f"- {l}" for l in labels))
    result = llm.parse(system="You design on-screen graphics for an educational YouTube channel.", prompt=prompt,
                       schema=LabelStyles, effort=cfg.settings["llm"]["judge_effort"],
                       fake=lambda: LabelStyles(styles=[default_style(l) for l in labels]))
    by_text = {st.label.strip().lower(): st for st in result.styles}
    return {l: by_text.get(l.strip().lower()) or default_style(l) for l in labels}


def _label_font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(LABEL_FONT), size) if LABEL_FONT.exists() else font(size)


def _layer(w: int, h: int) -> Image.Image:
    return Image.new("RGBA", (w, h), (0, 0, 0, 0))


GLYPH_SUBSTITUTES = {"→": "›", "←": "‹", "⇒": "›", "×": "x", "−": "-", "≥": ">=", "≤": "<="}


def _printable(text: str, f: ImageFont.FreeTypeFont) -> str:
    """Characters the label font lacks would draw as empty boxes: substitute (→ becomes ›) or drop them."""
    missing = f.getmask("\U0010FFFD").getbbox()   # the font's "no glyph" box
    def ok(ch: str) -> bool:
        return ch.isspace() or f.getmask(ch).getbbox() != missing
    out = []
    for ch in text:
        sub = ch if ok(ch) else GLYPH_SUBSTITUTES.get(ch, "")
        out.append(sub if all(ok(c) for c in sub) else "")
    return "".join(out)


def label_image(style: LabelStyle, w: int, h: int) -> Image.Image:
    """A full-frame RGBA overlay: a dark glass pill in the lower left with a yellow edge and glow, an icon tile and
    the label in white with its key words in yellow. The renderer animates it in and out."""
    k = h / 1080
    probe_font = _label_font(58)
    text, hl = _printable(style.label, probe_font), _printable(style.highlight.strip(), probe_font)
    at = text.lower().find(hl.lower()) if hl else -1
    runs = [(text, False)] if at < 0 else [(text[:at], False), (text[at:at + len(hl)], True), (text[at + len(hl):], False)]
    size = round(58 * k)
    f = _label_font(size)
    while f.getlength(text) > 0.62 * w and size > 28 * k:   # long labels shrink rather than run off the frame
        size -= 2
        f = _label_font(size)
    codes = icon_codepoints()
    glyph = codes.get(style.icon.strip().lower()) or codes.get("lightbulb")
    ph, pad, tile, gap, r = round(124 * k), round(14 * k), round(96 * k), round(28 * k), round(30 * k)
    x0, y0 = round(120 * k), h - round(70 * k) - ph
    text_x = x0 + (pad + tile + gap if glyph else round(40 * k))
    pw = text_x - x0 + round(f.getlength(text)) + round(44 * k)
    box = (x0, y0, x0 + pw, y0 + ph)

    img = _layer(w, h)
    shadow = _layer(w, h)   # soft drop shadow
    ImageDraw.Draw(shadow).rounded_rectangle((box[0], box[1] + 10 * k, box[2], box[3] + 10 * k), r, fill=(0, 0, 0, 130))
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(18 * k)))
    # A yellow line along the bottom edge, bright at the left and fading out to the right, with a soft glow.
    line = _layer(w, h)
    ld, run_len = ImageDraw.Draw(line), pw * 0.75
    for x in range(round(x0 + r * 0.6), round(x0 + run_len)):
        a = round(255 * (1 - (x - x0) / run_len) ** 1.3)
        ld.line((x, box[3] - round(3 * k), x, box[3]), fill=ACCENT + (a,))
    img.alpha_composite(line.filter(ImageFilter.GaussianBlur(10 * k)))
    img.alpha_composite(line.filter(ImageFilter.GaussianBlur(4 * k)))

    grad = Image.new("RGBA", (pw, ph))   # glass: dark, slightly lighter at the top
    gd = ImageDraw.Draw(grad)
    for y in range(ph):
        t = y / ph
        gd.line((0, y, pw, y), fill=(round(46 - 32 * t), round(46 - 32 * t), round(52 - 34 * t), round(205 + 20 * t)))
    mask = Image.new("L", (pw, ph), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, pw - 1, ph - 1), r, fill=255)
    pill = _layer(w, h)
    pill.paste(grad, (x0, y0), mask)
    ImageDraw.Draw(pill).rounded_rectangle(box, r, outline=(255, 255, 255, 45), width=max(1, round(1.5 * k)))
    img.alpha_composite(pill)

    edge = _layer(w, h)     # yellow edge hugging the left end of the pill
    ImageDraw.Draw(edge).rounded_rectangle(box, r, outline=ACCENT + (255,), width=round(5 * k))
    keep = _layer(w, h)
    keep.paste(edge.crop((0, 0, x0 + round(2.2 * r), h)), (0, 0))
    img.alpha_composite(keep)
    img.alpha_composite(line)   # the crisp bottom line, over the pill

    d = ImageDraw.Draw(img)
    cy = y0 + ph / 2
    if glyph:
        tb = (x0 + pad, y0 + pad, x0 + pad + tile, y0 + pad + tile)
        d.rounded_rectangle(tb, round(22 * k), fill=(74, 62, 10, 235), outline=ACCENT + (110,), width=max(1, round(2 * k)))
        d.text(((tb[0] + tb[2]) / 2, (tb[1] + tb[3]) / 2), glyph, font=ImageFont.truetype(str(ICON_FONT), round(60 * k)),
               fill=(248, 248, 248, 255), anchor="mm")
    x = text_x
    for part, accent in runs:
        if part:
            d.text((x, cy), part, font=f, fill=(ACCENT if accent else (250, 250, 250)) + (255,), anchor="lm")
            x += f.getlength(part)
    return img


def _ai_clip(out_dir: Path, line: int | None) -> dict | None:
    """The clip made for this script line in Google Flow (ai_clips/line_NNN.mp4), if there is a readable one."""
    path = out_dir / "ai_clips" / f"line_{line:03d}.mp4" if line is not None else None
    info = _video_info(path) if path and path.exists() else None
    return {"path": str(path), "length": info[2], "key": f"ai:{path.name}"} if info else None


def ai_prompt(out_dir: Path, line: int | None) -> str:
    """What the Flow clip for this line was made to show (ai_clips/prompts.json), or "" if not recorded."""
    store = out_dir / "ai_clips" / "prompts.json"
    if line is None or not store.exists():
        return ""
    try:
        return str(json.loads(store.read_text(encoding="utf-8")).get(f"line_{line:03d}", "")).strip()
    except (ValueError, AttributeError):
        return ""


def _frame(clip: dict, at: float, out: Path, w: int, h: int) -> Image.Image:
    """One frame of the clip (bars cropped), cover-fitted and saved as a jpg."""
    ffmpeg("-ss", f"{at:.3f}", "-i", clip["path"], *(["-vf", clip["crop"]] if clip.get("crop") else []),
           "-frames:v", "1", "-q:v", "2", str(out))
    with Image.open(out) as frame:
        img = cover(frame, w, h)
    img.save(out, quality=92)
    return img


def stock_source(cfg: Config, extra_exclude: list[str] = ()) -> StockSource | None:
    """The configured library; `extra_exclude` adds this video's own rejections (from the checklist review)."""
    EXCLUDED.clear()
    EXCLUDED.update(str(x) for x in [*(cfg.settings["assets"].get("exclude") or []), *extra_exclude])
    a = cfg.settings["assets"]
    provider = "cards" if cfg.dry_run else a["provider"]
    if provider not in SOURCES:
        return None
    cache, height = cfg.media_dir / "_stock", cfg.settings["render"]["height"]
    extras = [EXTRA_SOURCES[x](cache, height) for x in (a.get("extra_sources") or []) if x in EXTRA_SOURCES]
    main = SOURCES[provider](cache, height)
    source = MultiSource([main, *extras], cache, height) if extras else main
    source.use_photos = a.get("prefer") != "video_only"
    return source


def make_shots(cfg: Config, shots: list[dict], out_dir: Path, llm: LLM | None = None, topic: str = "") -> list[str]:
    """Picks each shot's visual: a stock clip if `assets.prefer` is video, else (or failing that) a photo,
    else a title card. Searches come from search_plan (the plan's query, then its broader alt) when an LLM is given.
    Writes an unlabelled shot_XXX.jpg for every shot and label_XXX.png for shots with on-screen text; sets
    shot["clip"] = {path, start, ...} for clip shots and shot["still"] (which picture it is) for the others,
    so the renderer can keep one zoom across repeats. Returns the credits."""
    w, h = cfg.settings["render"]["width"], cfg.settings["render"]["height"]
    reject_file = out_dir / "review_exclude.json"   # stock results the checklist review rejected for this video
    source = stock_source(cfg, json.loads(reject_file.read_text(encoding="utf-8")) if reject_file.exists() else [])
    want_video = cfg.settings["assets"].get("prefer") in ("video", "video_only")
    from . import graphics   # (graphics imports this module for the label font)
    drawn = graphics.load(out_dir)["lines"]   # lines shown as explainer graphics need no footage
    plan, reviewed, styles = _planning(cfg, llm, source, [s for s in shots if s.get("line") not in drawn and not s.get("intro")], out_dir, topic)
    broll = plan.get(broll_key(topic)) if topic else None
    broll_queries = [broll.query, broll.alt, *broll.extra] if broll else []
    first_shot: dict[str, dict] = {}   # visual note -> its first shot (line and section), for borrowing nearby footage
    for s in shots:
        first_shot.setdefault(s["visual"], s)
    held_s = 0.0   # how long the current take has been running on / holding for lines without footage
    # When a shot finds nothing on-topic, the previous take runs on (or its last frame holds) rather than
    # cutting to a card that reads out the script's visual note.
    prev_clip, prev = None, None   # prev = (frame, still id) of the last still shot
    ai_used: collections.Counter = collections.Counter()   # line -> seconds of its AI clip already shown
    line_span: collections.Counter = collections.Counter()   # line -> seconds the line is on screen
    for s in shots:
        line_span[s.get("line")] += s["duration"]
    pinned, pinned_used = _approved_footage(out_dir), set()
    for i, shot in enumerate(shots):
        jpg = out_dir / f"shot_{i:03d}.jpg"
        if shot.get("intro"):
            sting = {"path": str(ROOT / "assets" / "intro.mp4"), "start": 0, "length": shot["duration"], "key": "intro"}
            shot.update(clip=sting, origin="graphic", source_key="intro")
            _frame(sting, 2.0, jpg, w, h)
            prev_clip, prev, held_s = None, None, 0.0
            continue
        if shot.get("line") in drawn:   # the graphic carries the words, so no label on top of it
            frame = graphics.draw(drawn[shot["line"]], w, h)
            frame.save(jpg, quality=92)
            shot.update(label="", origin="graphic", still=f"graphic:{shot['line']}", source_key="")
            prev_clip, prev, held_s = None, (frame, shot["still"]), 0.0
            continue
        if shot["label"]:
            label_image(styles[shot["label"]], w, h).save(out_dir / f"label_{i:03d}.png")
        if ai := _ai_clip(out_dir, shot.get("line")):   # made for this line, so it beats any stock result
            # A line longer than its clip plays the clip slowly across the whole line (never below AI_MIN_RATE of
            # normal speed), instead of freezing on the last frame.
            rate = min(1.0, max(AI_MIN_RATE, (ai["length"] - 0.5) / max(line_span[shot["line"]], 0.1)))
            start = round(min(ai_used[shot["line"]], max(0.0, ai["length"] - 0.5)), 2)   # past the end: hold the last frame
            ai_used[shot["line"]] += shot["duration"] * rate
            shot["clip"] = prev_clip = {**ai, "start": start, "rate": rate,
                                        "used": min(shot["duration"] * rate, ai["length"] - start)}
            shot.update(origin="ai_clip", source_key=ai["key"])
            if made_for := ai_prompt(out_dir, shot["line"]):   # reviewed against what the clip was made to show
                shot["visual"] = made_for
            _frame(ai, start, jpg, w, h)
            prev, held_s = None, 0.0
            if source:
                source.credits.add(AI_CREDIT)
            continue
        p, ok = plan.get(shot["visual"]), reviewed.get(shot["visual"])
        searches = list(dict.fromkeys([(p.query, p.must), (p.alt, p.must), *[(q, "") for q in p.extra]])) if p \
            else [(shot["visual"], "")]
        # A line keeps the footage the review already passed for it. Without this, the picker's "prefer unused
        # clips" rule shifted later lines' picks whenever an earlier line changed, and every new pick was reviewed.
        mine = pinned.get(shot.get("line"), set()) - pinned_used
        clip = next((c for q, m in searches if (c := source.video(q, shot["duration"], shot["variant"], m, mine))), None) \
            if source and want_video and mine else None
        if clip:
            pinned_used.add(clip["key"])
        clip = clip or (next((c for q, m in searches if (c := source.video(q, shot["duration"], shot["variant"], m, ok))), None)
                        if source and want_video else None)
        img = next((im for q, m in searches if (im := source.photo(q, shot["variant"], m, ok))), None) \
            if source and not clip else None
        shot["origin"] = "own" if clip or img else "held"   # "held": no footage of its own (see review.rejections)
        # No new footage for this shot. If the previous shot is the same line, its own take simply runs on (or its
        # picture keeps zooming): that is still this line's footage. Otherwise borrow footage approved for nearby
        # lines of the same section, else let the previous take run on for a few seconds, else general b-roll of
        # the subject, else a short hold.
        same_line = i > 0 and shots[i - 1].get("line") == shot.get("line") is not None and shots[i - 1]["origin"] == "own"
        can_run_on = bool(prev_clip) and prev_clip["start"] + prev_clip["used"] + shot["duration"] + 0.5 <= prev_clip["length"]
        if not clip and not img and same_line:   # run on, else hold its last frame (a slow zoom) further down
            if can_run_on:
                clip = {**prev_clip, "start": round(prev_clip["start"] + prev_clip["used"], 2)}
            shot["origin"] = "own"
        elif source and not clip and not img:
            clip, img, shot["origin"] = _borrow(source, _section_pool(shot, plan, reviewed, first_shot), shot, i,
                                                want_video, "section")
        may_hold = held_s + shot["duration"] <= MAX_HOLD_S
        if not clip and not img and shot["origin"] == "held" and may_hold and can_run_on:
            clip = {**prev_clip, "start": round(prev_clip["start"] + prev_clip["used"], 2)}
        elif source and not clip and not img and shot["origin"] == "held" and broll_queries \
                and (not may_hold or not (prev_clip or prev)):
            ok_b = reviewed.get(broll_key(topic))
            clip, img, shot["origin"] = _borrow(source, [(q, "", ok_b) for q in broll_queries], shot, i, want_video, "broll")
        held_s = held_s + shot["duration"] if shot["origin"] == "held" else 0.0
        if clip:
            shot["clip"] = prev_clip = {**clip, "used": shot["duration"]}
            shot["source_key"] = clip.get("key", "")
            _frame(clip, clip["start"], jpg, w, h)
            prev = None
            continue
        if img:
            frame, still, key = cover(img, w, h), f"photo:{img.info.get('stock_key')}", img.info.get("stock_key", "")
        elif prev_clip:   # hold the last frame the viewer saw
            end = max(prev_clip["start"], prev_clip["start"] + prev_clip["used"] - 0.05)
            frame, still, key = _frame(prev_clip, end, jpg, w, h), f"frame:{prev_clip['path']}:{end:.2f}", prev_clip.get("key", "")
        elif prev:
            frame, still = prev
            key = shots[i - 1].get("source_key", "")
        else:
            frame, still, key = title_card(shot["visual"], w, h), f"card:{shot['visual']}", ""
            shot["origin"] = "card"
        frame.save(jpg, quality=92)
        shot["still"], shot["source_key"] = still, key
        prev_clip, prev = None, (frame, still)
    _save_registry(out_dir, source, shots)
    return sorted(source.credits) if source else []


def _approved_footage(out_dir: Path) -> dict[int, set[str]]:
    """{line: stock keys the footage review passed for that line} from _review/footage_ok.json ("line:key")."""
    f = out_dir / "_review" / "footage_ok.json"
    out: dict[int, set[str]] = collections.defaultdict(set)
    for entry in (json.loads(f.read_text(encoding="utf-8")) if f.exists() else []):
        line, _, key = str(entry).partition(":")
        if line.isdigit() and key:
            out[int(line)].add(key)
    return out


def _save_registry(out_dir: Path, source: StockSource | None, shots: list[dict]) -> None:
    """_review/assets.json: where every asset the shots use came from (merged with earlier rounds), so the licence
    gate checks recorded facts rather than guessing from a key's name."""
    path = out_dir / "_review" / "assets.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    known = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    known.update(source.registry if source else {})
    for s in shots:
        key = s.get("source_key") or ""
        if key.startswith("ai:"):
            known[key] = {"kind": "ai_clip", "provider": "google_flow", "file": key[3:], "page": "", "user": "you", "licence": ""}
        elif key == "intro":
            flow = (ROOT / "assets" / "intro_flow.mp4").exists()
            known[key] = {"kind": "ai_clip" if flow else "own", "provider": "google_flow" if flow else "own",
                          "file": "assets/intro.mp4", "page": "", "user": "you", "licence": ""}
    path.write_text(json.dumps(known, indent=1), encoding="utf-8")


def _section_pool(shot: dict, plan: dict[str, StockSearch], reviewed: dict[str, set[str]],
                  first_shot: dict[str, dict]) -> list[tuple[str, str, set[str]]]:
    """(query, must, approved keys) of the other visual notes in the shot's section, nearest line first."""
    near = sorted((v for v, s in first_shot.items() if v != shot["visual"] and v in plan and reviewed.get(v)
                   and s.get("section") == shot.get("section")),
                  key=lambda v: abs(first_shot[v].get("line", 0) - shot.get("line", 0)))
    return [(q, m, reviewed[v]) for v in near for q, m in ((plan[v].query, plan[v].must), (plan[v].alt, plan[v].must))]


def _borrow(source: StockSource, pool: list[tuple[str, str, set[str] | None]], shot: dict, i: int, want_video: bool,
            origin: str) -> tuple[dict | None, Image.Image | None, str]:
    """The first clip (else photo) from other approved searches that is still under its use cap."""
    for q, m, ok in pool if want_video else []:
        if (c := source.video(q, shot["duration"], i, m, ok)):
            return c, None, origin
    for q, m, ok in pool:
        if (im := source.photo(q, i, m, ok)):
            return None, im, origin
    return None, None, shot["origin"]


def _planning(cfg: Config, llm: LLM | None, source: StockSource | None, shots: list[dict], out_dir: Path,
              topic: str = "") -> tuple[dict[str, StockSearch], dict[str, set[str]], dict[str, LabelStyle]]:
    """The stock search plan, the reviews (tags, then preview images) and the label styles, cached in the video's
    folder per visual note and per label: a re-render only plans what is new (e.g. a rewritten visual note)."""
    visuals = list(dict.fromkeys(s["visual"] for s in shots))
    labels = list(dict.fromkeys(s["label"] for s in shots if s["label"]))
    live = bool(source and llm)
    cache = out_dir / "stock_plan.json"
    c = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
    same = c.get("version") == 4 and c.get("topic") == topic and c.get("live") == live
    plan = {v: StockSearch(**p) for v, p in c.get("plan", {}).items()} if same else {}
    reviewed = {v: set(k) for v, k in c.get("reviewed", {}).items()} if same else {}
    styles = {l: LabelStyle(**st) for l, st in c.get("styles", {}).items()} if same else {}
    new = [v for v in visuals if v not in plan]
    if live and new:
        new_plan = search_plan(cfg, llm, new, topic if broll_key(topic) not in plan else "")
        new_reviewed = review_candidates(cfg, llm, source, new_plan)
        _rescue(cfg, llm, source, list(new_plan), new_plan, new_reviewed)
        _vet_and_rescue(cfg, llm, source, list(new_plan), new_plan, new_reviewed, out_dir)
        plan.update(new_plan)
        reviewed.update(new_reviewed)
    if (new_labels := [l for l in labels if l not in styles]):
        styles.update(label_styles(cfg, llm, new_labels))
    _save_plan(cache, topic, visuals, labels, live, plan, reviewed, styles)
    return plan, reviewed, styles


def _rescue(cfg: Config, llm: LLM, source: StockSource, visuals: list[str], plan: dict[str, StockSearch],
            reviewed: dict[str, set[str]]) -> None:
    """Second chance for visual notes with too little usable footage: different searches, videos and photos."""
    def usable(keys: set[str]) -> set[str]:   # not excluded since the review (same rule as `excluded`)
        return {k for k in keys if not any(x == k or (not x.isdigit() and x in k) for x in EXCLUDED)}
    thin = [v for v in visuals if len(usable(reviewed.get(v, set()))) < MIN_APPROVED]
    if not thin:
        return
    rescue_searches(cfg, llm, thin, plan)
    for v, keys in review_candidates(cfg, llm, source, {v: plan[v] for v in thin if plan[v].extra}).items():
        reviewed[v] = reviewed.get(v, set()) | keys


def _vet_and_rescue(cfg: Config, llm: LLM, source: StockSource, visuals: list[str], plan: dict[str, StockSearch],
                    reviewed: dict[str, set[str]], out_dir: Path) -> None:
    """Visual vetting; notes it leaves thin get one more rescue, and the new results are vetted too."""
    vet_candidates(cfg, llm, source, plan, reviewed, out_dir / "_review")
    before = {v: set(k) for v, k in reviewed.items()}
    _rescue(cfg, llm, source, visuals, plan, reviewed)
    fresh = {v: reviewed[v] - before.get(v, set()) for v in reviewed if reviewed[v] - before.get(v, set())}
    if fresh:
        vet_candidates(cfg, llm, source, {v: plan[v] for v in fresh}, fresh, out_dir / "_review")
        for v in fresh:
            reviewed[v] = before.get(v, set()) | fresh[v]


def _save_plan(cache: Path, topic: str, visuals: list[str], labels: list[str], live: bool, plan: dict[str, StockSearch],
               reviewed: dict[str, set[str]], styles: dict[str, LabelStyle]) -> None:
    cache.write_text(json.dumps({"version": 4, "topic": topic, "visuals": visuals, "labels": labels, "live": live,
                                 "plan": {v: p.model_dump() for v, p in plan.items()},
                                 "reviewed": {v: sorted(k) for v, k in reviewed.items()},
                                 "styles": {l: st.model_dump() for l, st in styles.items()}}, indent=1), encoding="utf-8")


def thumbnail_photo(cfg: Config, query: str, out: Path) -> bool:
    """A stock photo of the video's subject for the thumbnail background (no on-screen label baked in)."""
    source = stock_source(cfg)
    if source:
        source.use_photos = True   # a thumbnail background is not a shot
    img = source.photo(query, 0) if source and query else None
    if img:
        cover(img, 1280, 720).save(out, quality=92)
    return bool(img)

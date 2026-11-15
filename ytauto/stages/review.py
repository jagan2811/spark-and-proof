"""Stage 5b: the quality checklist (docs/QUALITY_CHECKLIST.md), run on every finished video.

Automatic checks measure the script, the voice track, the shots and the packaging. Vision checks show Claude
contact sheets of the shots and the thumbnails. Shots it rejects become per-video exclusions
(review_exclude.json), so the pipeline can pick other footage and render again."""
from __future__ import annotations

import collections
import hashlib
import json
import re
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw

from ..config import Config
from ..llm import LLM, parallel_map
from ..media_tools import ffmpeg, run
from ..schemas import FrameReview, Script, ThumbReview
from . import assets, parallax

TILE_W, TILE_H, BAR_H, COLS, ROWS = 384, 216, 34, 4, 4
SHEETS_PER_CALL = 4
FOOTAGE_PROBLEMS = {"off_topic", "cutout", "illustration", "people", "animal", "other"}

AFTER_RENDER = {"A1", "A2", "A3", "P1", "F1"}   # checklist items that need final.mp4

REVIEW_RULES_SHORT = """- off_topic: doesn't show the note's subject. A metaphor counts only when the narration itself makes it; a mood
  shot (mountains, sky, sunrise, forest, road, door, city skyline) under a technical line is off_topic
- cutout: a product cut-out on a plain white or transparent background, or a broken, striped or glitched picture
- illustration: a cartoon, illustration, 3D character or AI-looking artwork
- people: a posed model or glamour shot, or people that have nothing to do with the note
- animal: an animal that has nothing to do with the note
- text: burned-in text, captions or a watermark
Be fair to sensible metaphors and to establishing shots of the right place.
A dark navy card with a faint grid and clean text is the channel's own explainer graphic: flag it only if its
text is cut off, unreadable or contradicts the narration.
A shot marked [AI clip] is a deliberate, disclosed AI-generated clip: judge whether it fits the line and looks
clean, not whether it looks AI-made. Its small "Veo" mark in the bottom-right corner is required; don't report it."""

REVIEW_RULES = """You are the final quality reviewer for '{channel}', an evidence-based science channel.
Each image is a contact sheet of numbered frames (#n under each frame) from one video. The list below gives,
for each shot number, the script's visual note and the narration it plays under. Report ONLY shots with a problem:
- off_topic: doesn't show what the narration is about. A metaphor counts only when the narration itself makes it
  ("take out one brick" can show bricks); a mood shot (mountains, sky, sunrise, forest, road, door, city skyline)
  under a line about research, data, code or a technical idea is off_topic, however pretty
- cutout: a product cut-out on a plain white or transparent background, or a broken, striped or glitched picture
- illustration: a cartoon, illustration, 3D character or AI-looking artwork
- people: a posed model or glamour shot, or people that have nothing to do with the line
- animal: an animal that has nothing to do with the line
- text: burned-in subtitles or captions, or a watermark. (The dark rounded label in the lower left with an icon
  and white/yellow words is the channel's intended on-screen label: that is fine.)
- label: that label is cut off, unreadable, or its words are garbled
- other: anything else a viewer would find jarring
Be strict about cut-outs, illustrations, glamour shots and burned-in subtitles. Be fair to metaphors the
narration itself uses and to establishing shots of the right place.
A dark navy card with a faint grid and clean text is the channel's own explainer graphic: flag it only if its
text is cut off, unreadable or contradicts the narration.
A shot marked [AI clip] is a deliberate, disclosed AI-generated clip: judge whether it fits the line and looks
clean, not whether it looks AI-made. Its small "Veo" mark in the bottom-right corner is required; don't report it."""


def _sheet(tiles: list[tuple[int, Image.Image, str]], out: Path) -> None:
    sheet = Image.new("RGB", (COLS * TILE_W, ROWS * (TILE_H + BAR_H)), (16, 16, 18))
    d = ImageDraw.Draw(sheet)
    f = assets.font(20)
    for n, (shot, img, note) in enumerate(tiles):
        x, y = (n % COLS) * TILE_W, (n // COLS) * (TILE_H + BAR_H)
        sheet.paste(img.convert("RGB").resize((TILE_W, TILE_H)), (x, y))
        d.text((x + 6, y + TILE_H + 6), f"#{shot}  {textwrap.shorten(note, 30)}", font=f, fill=(255, 214, 10))
    sheet.save(out, quality=85)


def _review_tiles(cfg: Config, llm: LLM, tiles: list[tuple[int, Image.Image, str]], notes: dict[int, str],
                  work: Path, tag: str) -> list[dict]:
    """Shows the tiles to Claude in batches of contact sheets; returns [{"shot", "problem", "detail"}]."""
    work.mkdir(exist_ok=True)
    per_sheet = COLS * ROWS
    sheets = []
    for n in range(0, len(tiles), per_sheet):
        path = work / f"{tag}_{n // per_sheet:02d}.jpg"
        _sheet(tiles[n:n + per_sheet], path)
        sheets.append((path, tiles[n:n + per_sheet]))
    def review_batch(b: int) -> list[dict]:
        batch = sheets[b:b + SHEETS_PER_CALL]
        shown = [shot for _, ts in batch for shot, _, _ in ts]
        prompt = REVIEW_RULES.replace("{channel}", cfg.niche["channel_name"]) + "\n\nShots on these sheets:\n" + "\n".join(f"#{s}: {notes[s]}" for s in shown)
        result = llm.parse(system="You review finished videos frame by frame.", prompt=prompt, schema=FrameReview,
                           effort=cfg.settings["llm"]["judge_effort"], images=[p for p, _ in batch],
                           fake=lambda: FrameReview(issues=[]))
        return [i.model_dump() for i in result.issues if i.shot in shown]

    # Batches are independent: reviewed at the same time, results joined in order.
    return [i for found in parallel_map(cfg, review_batch, range(0, len(sheets), SHEETS_PER_CALL)) for i in found]


def _notes(script: Script, shots: list[dict]) -> dict[int, str]:
    lines = script.lines()
    return {i: ("[AI clip] " if s.get("origin") == "ai_clip" else "")
            + f"{s['visual']} | \"{textwrap.shorten(lines[s['line']].narration, 110)}\"" for i, s in enumerate(shots)}


def footage(cfg: Config, llm: LLM, script: Script, shots: list[dict], d: Path) -> list[dict]:
    """Before rendering: every shot's picture with its label composited on, as the viewer will see it."""
    tiles = []
    for i, s in enumerate(shots):
        # Shrink to tile size straight away: 250 full-HD frames held at once would need gigabytes.
        img = assets.load_image(d / f"shot_{i:03d}.jpg").convert("RGBA").resize((TILE_W * 2, TILE_H * 2))
        label = d / f"label_{i:03d}.png"
        if s["label"] and label.exists():
            img.alpha_composite(assets.load_image(label).convert("RGBA").resize(img.size))
        tiles.append((i, img.convert("RGB").resize((TILE_W, TILE_H)), s["visual"]))
    # A tile that was reviewed clean and hasn't changed (same picture, label and note) isn't sent again: restarts and
    # later rounds only review what is new.
    notes = _notes(script, shots)
    seen_file = d / "_review" / "tiles_clean.json"
    seen = set(json.loads(seen_file.read_text(encoding="utf-8"))) if seen_file.exists() else set()
    sig = {i: hashlib.md5(img.tobytes() + notes[i].encode("utf-8")).hexdigest() for i, img, _ in tiles}
    todo = [t for t in tiles if sig[t[0]] not in seen]
    issues = _review_tiles(cfg, llm, todo, notes, d / "_review", "shots") if todo else []
    flagged = {i["shot"] for i in issues}
    if not cfg.dry_run:
        seen_file.parent.mkdir(parents=True, exist_ok=True)
        seen_file.write_text(json.dumps(sorted(seen | {sig[i] for i, _, _ in todo if i not in flagged})), encoding="utf-8")
    return issues


def final_frames(cfg: Config, llm: LLM, script: Script, shots: list[dict], d: Path, samples: int = 32) -> list[dict]:
    """After rendering: frames from final.mp4 itself, which shows the render (labels, no subtitles, no glitches)."""
    starts, t = [], 0.0
    for s in shots:
        starts.append(t)
        t += s["duration"]
    labelled = [i for i, s in enumerate(shots) if s["label"]]
    picks = sorted({round(k * (len(shots) - 1) / max(samples - 1, 1)) for k in range(samples)}
                   | set(labelled[::max(1, len(labelled) // 12)]))   # plus about 12 labelled shots
    work = d / "_review"
    work.mkdir(exist_ok=True)
    tiles = []
    for i in picks:
        at = starts[i] + min(shots[i]["duration"] * 0.6, 1.5)   # labels are fully in after 0.45 s
        out = work / f"final_{i:03d}.jpg"
        ffmpeg("-ss", f"{at:.2f}", "-i", str(d / "final.mp4"), "-frames:v", "1", "-vf", f"scale={TILE_W * 2}:-2", str(out))
        tiles.append((i, assets.load_image(out).resize((TILE_W, TILE_H)), shots[i]["visual"]))
    return _review_tiles(cfg, llm, tiles, _notes(script, shots), work, "final")


def rejections(shots: list[dict], issues: list[dict]) -> list[str]:
    """Stock results to exclude so a re-render picks something else: the footage a flagged shot chose for itself.
    A shot that only continues or holds the previous shot's take is not the take's fault."""
    keys = []
    for i in issues:
        s = shots[i["shot"]]
        own = s.get("origin") == "own"
        borrowed = s.get("origin") in ("section", "broll")   # right for its own line, maybe not for this one
        if s.get("source_key") and i["problem"] in FOOTAGE_PROBLEMS and (own or (borrowed and i["problem"] != "off_topic")):
            keys.append(s["source_key"])
    return sorted(set(keys))


def thumbnails(cfg: Config, llm: LLM, script: Script, meta: dict, d: Path) -> list[dict]:
    """K2: the thumbnails as a viewer sees them, against what the video actually concludes."""
    paths = [d / t for t in meta.get("thumbnails", []) if (d / t).exists()]
    if not paths:
        return []
    proof = " ".join(l.narration for l in script.sections[-1].lines)
    prompt = (
        "These are the thumbnail options for a video, in order (thumbnail 1, 2, 3). Report a thumbnail only if its "
        "text contradicts or overpromises against what the video concludes, if its picture has stray captions or "
        "artefacts, or if the text is hard to read at phone size.\n\n"
        f"Video title: {script.title}\nWhat the video concludes: {textwrap.shorten(proof, 900)}\n"
        f"Thumbnail texts: {json.dumps(meta.get('thumbnail_texts', []))}")
    result = llm.parse(system="You review YouTube packaging for honesty and legibility.", prompt=prompt,
                       schema=ThumbReview, effort=cfg.settings["llm"]["judge_effort"], images=paths,
                       fake=lambda: ThumbReview(issues=[]))
    return [i.model_dump() for i in result.issues if 1 <= i.thumb <= len(paths)]


def uncovered_lines(shots: list[dict]) -> list[int]:
    """Script lines none of whose shots found footage of their own."""
    own: dict[int, bool] = {}
    for s in shots:
        own[s["line"]] = own.get(s["line"], False) or s.get("origin") in ("own", "graphic", "ai_clip")
    return sorted(line for line, ok in own.items() if not ok)


def _footage_key(s: dict) -> str | None:
    return f"{s['line']}:{s['source_key']}" if s.get("source_key") else None


def settle(d: Path, shots: list[dict], issues: list[dict]) -> list[dict]:
    """Footage the review has passed for a line stays passed in later runs (_review/footage_ok.json). The judge's
    off-topic call on a borderline clip can differ from run to run, so without this every re-run finds a 'new'
    weak shot. Every footage call is settled (off-topic, people, cut-out...): the review saw the same picture when it
    passed it, so a later call is a re-judgment, and each one used to swap an approved clip and start another loop.
    Problems that aren't about the footage (a label, text) are always reported."""
    store = d / "_review" / "footage_ok.json"
    ok = set(json.loads(store.read_text(encoding="utf-8"))) if store.exists() else set()
    kept = [i for i in issues if not (i["problem"] in FOOTAGE_PROBLEMS and _footage_key(shots[i["shot"]]) in ok)]
    flagged = {i["shot"] for i in kept}
    ok |= {k for n, s in enumerate(shots) if n not in flagged and (k := _footage_key(s))}
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text(json.dumps(sorted(ok), indent=1), encoding="utf-8")
    return kept


def lines_needing_clips(shots: list[dict], issues: list[dict]) -> list[int]:
    """Lines to make in Google Flow: no relevant stock clip of their own, or one the review calls off-topic."""
    off = {shots[i["shot"]]["line"] for i in issues if i["problem"] == "off_topic"
           and shots[i["shot"]].get("origin") not in ("graphic", "ai_clip")}
    return sorted(off | set(uncovered_lines(shots)))


def clip_appearances(shots: list[dict]) -> collections.Counter:
    """How many separate times each stock clip appears: a take running on across shots counts once."""
    uses: collections.Counter = collections.Counter()
    for n, s in enumerate(shots):
        key = s.get("source_key") if "clip" in s else None
        if key and (n == 0 or shots[n - 1].get("source_key") != key):
            uses[key] += 1
    return uses


def _audible_pauses(voice: Path) -> int:
    proc = run(["ffmpeg", "-hide_banner", "-i", str(voice), "-af", "silencedetect=noise=-45dB:d=0.7", "-f", "null", "-"])
    return len(re.findall(r"silence_end", proc.stderr))


# docs/QUALITY_CHECKLIST.md thresholds; settings.yaml `review` overrides them (validated in config.SETTING_LIMITS).
CHECK_DEFAULTS = {"max_fallback_share": 0.05, "max_card_share": 0.02, "min_varied_pace": 0.15, "max_slow_share": 0.35,
                  "pause_seconds": 0.8, "pauses_per_minute": 0.5, "min_audible_pauses": 0.8}


def checklist(cfg: Config, script: Script, score: float | None, timings: dict, shots: list[dict], meta: dict,
              qa_report: dict, shot_issues: list[dict], thumb_issues: list[dict], d: Path, rendered: bool = True) -> dict:
    """Every item of docs/QUALITY_CHECKLIST.md: {"passed", "items": [{"id", "ok", "detail"}]}. Before the render
    (`rendered` False), the items only the finished file can answer are left out."""
    items = []
    qa = {c["name"]: c for c in qa_report["checks"]}
    lim = CHECK_DEFAULTS | {k: v for k, v in (cfg.settings.get("review") or {}).items() if k in CHECK_DEFAULTS}

    def add(item_id: str, ok: bool, detail: str) -> None:
        items.append({"id": item_id, "ok": bool(ok), "detail": detail})

    def qa_ok(*names: str) -> tuple[bool, str]:
        found = [qa[n] for n in names if n in qa]
        return all(c["ok"] for c in found) and len(found) == len(names), "; ".join(c["detail"] for c in found)

    f, lines = cfg.niche["format"], script.lines()
    spark = script.sections[0]
    spark_words = sum(len(l.narration.split()) for l in spark.lines)
    add("S1", spark.heading == cfg.niche["storytelling"]["first_heading"] and spark_words <= f["hook_max_words"] and "?" in " ".join(l.narration for l in spark.lines),
        f"'{spark.heading}', {spark_words} words (max {f['hook_max_words']}), poses a question")
    add("S2", score is not None and score >= cfg.settings["scoring"]["script_threshold"],
        f"script score {score} (threshold {cfg.settings['scoring']['script_threshold']})")
    add("S3", script.sections[-1].heading == cfg.niche["storytelling"]["last_heading"] and len(script.sources) >= 3
        and lines[-1].narration == cfg.niche["signature_outro"],
        f"last section '{script.sections[-1].heading}', {len(script.sources)} sources, outro last")

    v = cfg.settings["voice"]
    add("N1", v["provider"] != "kokoro" or v["kokoro_voice"] == "bm_george", f"{v['provider']} / {v.get('kokoro_voice')}")
    paces = collections.Counter(l.pace for l in lines)
    varied, slow = 1 - paces["normal"] / len(lines), paces["slow"] / len(lines)
    add("N2", set(paces) <= {"slow", "normal", "fast"} and varied >= lim["min_varied_pace"] and slow <= lim["max_slow_share"],
        f"{varied:.0%} of lines slow or fast, {slow:.0%} slow")
    planned = sum(l.pause_after >= lim["pause_seconds"] for l in lines)
    heard = _audible_pauses(d / "voice.mp3")
    minutes = timings["duration"] / 60
    add("N3", planned >= minutes * lim["pauses_per_minute"] and heard >= lim["min_audible_pauses"] * planned,
        f"{planned} planned pauses of {lim['pause_seconds']:g} s+ ({planned / minutes:.1f}/min), {heard} audible")

    add("A1", *qa_ok("audio_continuity"))
    add("A2", *qa_ok("dead_air"))
    add("A3", *qa_ok("loudness"))

    add("P1", *qa_ok("video_stream", "duration", "target_length"))
    text_issues = [i for i in shot_issues if i["problem"] == "text"]
    add("P2", (d / "captions.srt").exists() and not text_issues,
        "captions.srt shipped separately; " + (f"text seen on shots {[i['shot'] for i in text_issues]}" if text_issues else "no burned-in text seen"))
    # A shot with no footage of its own runs on the previous take; a few of those may drift off the line's topic.
    off = [i for i in shot_issues if i["problem"] == "off_topic"]
    own_off = [i for i in off if shots[i["shot"]].get("origin") == "own"]
    held_off = len(off) - len(own_off)
    add("P3", not own_off and held_off <= lim["max_fallback_share"] * len(shots),
        f"{len(own_off)} off-topic shot(s) with their own footage, {held_off} using fallback footage (max {int(lim['max_fallback_share'] * len(shots))})"
        + (": " + "; ".join(f"#{i['shot']} {i['detail']}" for i in own_off[:6]) if own_off else ""))
    for item_id, problems, what in (("P4", {"cutout"}, "cut-out/glitch"),
                                    ("P5", {"illustration", "people", "animal", "other"}, "illustration/people/animal/other")):
        bad = [i for i in shot_issues if i["problem"] in problems]
        add(item_id, not bad, f"{len(bad)} {what} shot(s)" + (": " + "; ".join(f"#{i['shot']} {i['detail']}" for i in bad[:6]) if bad else ""))
    uses = clip_appearances(shots)
    worst = uses.most_common(1)[0] if uses else ("", 0)
    add("P6", worst[1] <= assets.MAX_CLIP_USES, f"most-used clip appears {worst[1]}x (max {assets.MAX_CLIP_USES})")
    from .render import zoom_plan
    zooms = zoom_plan(shots)
    smooth = all(abs(zooms[i][1] - zooms[i + 1][0]) < 1e-6 for i in zooms if i + 1 in zooms
                 and shots[i].get("still") and shots[i].get("still") == shots[i + 1].get("still"))
    add("P7", smooth, "repeated stills share one continuous move; stills get 3D motion" if cfg.settings["render"].get("parallax") and parallax.available() else "repeated stills share one continuous zoom; stills upscaled 4x before zooming")
    cards = sum(1 for s in shots if s.get("origin") == "card")
    add("P8", cards <= lim["max_card_share"] * len(shots), f"{cards} title card(s) in {len(shots)} shots")

    labelled = [i for i, s in enumerate(shots) if s["label"]]
    styles = (json.loads((d / "stock_plan.json").read_text(encoding="utf-8")).get("styles", {})
              if (d / "stock_plan.json").exists() else {})
    codes = assets.icon_codepoints()
    unstyled = [l for l in {shots[i]["label"] for i in labelled}
                if l not in styles or styles[l]["icon"] not in codes
                or (styles[l]["highlight"] and styles[l]["highlight"].lower() not in l.lower())]
    add("L1", not unstyled and assets.LABEL_FONT.exists() and assets.ICON_FONT.exists(),
        f"{len(labelled)} labels; " + (f"icon/highlight fell back for {unstyled[:4]}" if unstyled else "all with icon and highlight"))
    label_issues = [i for i in shot_issues if i["problem"] == "label"]
    add("L2", not label_issues, "animated in/out by the renderer; " +
        (f"label problems on shots {[i['shot'] for i in label_issues]}" if label_issues else "readable in the frames reviewed"))

    titles = meta.get("titles", [])
    add("K1", len(titles) == 5 and all(len(t) <= 60 for t in titles), f"{len(titles)} titles, longest {max(map(len, titles), default=0)} chars")
    add("K2", (d / "thumb_bg.jpg").exists() and len(meta.get("thumbnails", [])) == 3 and not thumb_issues,
        "subject photo background; " + ("; ".join(f"thumb {i['thumb']}: {i['problem']}" for i in thumb_issues) if thumb_issues else "no contradictions"))
    desc = meta.get("description", "")
    src_block = desc.split("Sources\n", 1)[1].split("\n\n")[0] if "Sources\n" in desc else ""
    whole = all(l.startswith("- ") for l in src_block.splitlines())
    add("K3", len(desc) <= 4900 and "\n0:00 " in desc and whole and "Visuals" in desc,
        f"{len(desc)} chars, chapters from 0:00: {'0:00 ' in desc}, sources whole lines: {whole}")
    add("K4", 8 <= len(meta.get("tags", [])) <= 15, f"{len(meta.get('tags', []))} tags")

    leftovers = [p.name for p in d.iterdir() if re.match(r"(clip_\d+\.mp4|visuals\.mp4|mix\.wav|level\.wav)$", p.name)]
    add("F1", (d / "final.mp4").exists() and (d / "captions.srt").exists() and len(meta.get("thumbnails", [])) == 3 and not leftovers,
        "outputs present" + (f"; leftovers {leftovers[:3]}" if leftovers else ", no leftovers"))
    items = [i for i in items if rendered or i["id"] not in AFTER_RENDER]
    return {"passed": all(i["ok"] for i in items), "items": items}


def write_report(report: dict, rounds: list[str], path: Path) -> None:
    doc = Path(__file__).resolve().parents[2] / "docs" / "QUALITY_CHECKLIST.md"
    names = dict(re.findall(r"^\| (\w\d) \| (.+?) \|", doc.read_text(encoding="utf-8"), re.M)) if doc.exists() else {}
    out = ["# Quality checklist", "", f"Result: **{'PASSED' if report['passed'] else 'FAILED'}** "
           f"({sum(i['ok'] for i in report['items'])}/{len(report['items'])} items)", "", "| | ID | Requirement | Result |", "|---|---|---|---|"]
    for i in report["items"]:
        out.append(f"| {'✅' if i['ok'] else '❌'} | {i['id']} | {names.get(i['id'], '')} | {i['detail']} |")
    out += ["", "## Review rounds", ""] + [f"- {r}" for r in rounds]
    path.write_text("\n".join(out) + "\n", encoding="utf-8")

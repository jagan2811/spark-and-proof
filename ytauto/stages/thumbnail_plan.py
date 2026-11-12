"""Thumbnail concepts, planned from the whole script before any image is made.

One Claude call reads the title options and the complete script, names the video's central curiosity and its most
surprising visual moment, and proposes at least five genuinely different concepts (mystery, unexpected, scale,
hidden world, consequence). Each concept is scored on niche.yaml `packaging.thumbnail.scoring`, with an image prompt
(no text in the image: the words are added in code), a negative prompt, an accuracy check against named script
lines and an A/B hypothesis. Code then rejects anything misleading, over the word limit, across a red line or
repeating the title, ranks the rest, and picks one recommendation plus two genuinely different A/B alternatives.

The score ranks concepts; it is never a CTR prediction, and it never overrides accuracy. Pick the A/B winner with
YouTube Studio's Test & Compare, judging impressions, CTR, watch time and retention together over enough views.
"""
from __future__ import annotations

import difflib
import json
import re
from pathlib import Path

from PIL import Image, ImageStat

from .. import niche
from ..config import Config
from ..llm import LLM
from ..schemas import Script, ThumbConcept, ThumbPlan, ThumbScore

STOP = {"the", "a", "an", "of", "and", "to", "in", "is", "it", "on", "for", "how", "why", "what", "this", "that", "can"}
MOBILE_WIDTH = 168        # YouTube's smallest list thumbnail, in pixels
MIN_MOBILE_TEXT_PX = 10   # text cap height at that width


def spec(cfg: Config) -> dict:
    return cfg.niche["packaging"]["thumbnail"]


def weighted(cfg: Config, c: ThumbConcept) -> float:
    w = spec(cfg)["scoring"]
    return round(sum(w[s.criterion]["weight"] * max(0, min(10, s.score)) / 10 for s in c.scores if s.criterion in w), 1)


def band(cfg: Config, score: float) -> str:
    return next(label for floor, label in spec(cfg)["bands"] if score >= floor)


def _key_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9']+", text.lower()) if w not in STOP}


def concept_problems(cfg: Config, c: ThumbConcept, titles: list[str], n_lines: int) -> list[str]:
    """Why a concept can't be used, whatever it scores."""
    out = []
    words = c.text.split()
    if len(words) > spec(cfg)["max_words"]:
        out.append(f"text has {len(words)} words (max {spec(cfg)['max_words']})")
    if c.misleading:
        out.append(f"misleading: {c.accuracy_note}")
    if not c.supported_by_lines or any(not 0 <= i < n_lines for i in c.supported_by_lines):
        out.append("not tied to script lines that deliver its promise")
    out += [f"text crosses a red line ({r})" for r in niche.red_lines(c.text)]
    out += [f"text: {p}" for p in niche.brand_problems(cfg.niche, c.text)]
    for t in titles:
        shared = _key_words(c.text) & _key_words(t)
        if c.text and (c.text.lower() in t.lower() or len(shared) >= 2):
            out.append(f"text repeats the title \"{t}\" ({', '.join(sorted(shared)) or c.text})")
            break
    return out


def plan_problems(cfg: Config, plan: ThumbPlan) -> list[str]:
    """Why a whole answer can't be used: too few concepts, too few approaches, near-duplicates, missing scores."""
    out = [] if len(plan.concepts) >= 5 else [f"{len(plan.concepts)} concepts, need 5"]
    approaches = {c.approach for c in plan.concepts}
    if len(approaches) < 4:
        out.append(f"only {len(approaches)} different approaches")
    for i, a in enumerate(plan.concepts):
        for b in plan.concepts[i + 1:]:
            if difflib.SequenceMatcher(None, a.central_idea.lower(), b.central_idea.lower()).ratio() > 0.75:
                out.append(f"near-duplicate concepts: {a.central_idea[:50]}")
    names = set(spec(cfg)["scoring"])
    for c in plan.concepts:
        got = [s.criterion for s in c.scores]
        if set(got) != names or len(got) != len(names) or any(not 0 <= s.score <= 10 for s in c.scores):
            out.append(f"concept '{c.central_idea[:40]}' is not scored on exactly {sorted(names)} (0-10)")
    return out


def propose(cfg: Config, llm: LLM, script: Script, titles: list[str], feedback: list[str] = ()) -> ThumbPlan:
    s, n = spec(cfg), cfg.niche
    lines = "\n".join(f"{i} [{sec.heading}] {l.narration}" for i, (sec, l) in enumerate(
        (sec, l) for sec in script.sections for l in sec.lines))
    prompt = (
        "Plan YouTube thumbnails for this video. Don't just illustrate the topic: find the most surprising, visually "
        "powerful, curiosity-generating moment in the story and turn it into one image. The viewer should recognise "
        "the subject at once and still feel there is something important to discover. Optimise for qualified clicks: "
        "a thumbnail that disappoints viewers is a failure.\n"
        f"Return curiosity (the central curiosity), strongest_reveal (with its line numbers) and at least 5 concepts, "
        f"each a genuinely different approach from: {', '.join(s['approaches'])}; not variations of one idea. For each: "
        "central_idea, subject, background, camera (angle and composition: one focal point, depth, important things "
        "away from the edges, negative space), lighting (and palette: strong subject-background contrast, selective "
        f"accents), trigger, text (0-{s['max_words']} bold words, or \"\" when the image says it; never the title's "
        "words), why_click, title_synergy (the title gives context, the thumbnail the visual curiosity; neither "
        "reveals the answer), supported_by_lines (script lines proving the video delivers it), misleading and "
        "accuracy_note, scores 0-10 with a reason for exactly: "
        + "; ".join(f"{k} ({v['guide']})" for k, v in s["scoring"].items())
        + ", image_prompt (a detailed prompt for an image model, 16:9 1280x720; NO text, letters or numbers in the "
          f"image; channel style: {s['style']}), negative_prompt (start from: {s['negative']}), ab_hypothesis and "
          "ab_variable (the one visual variable it would test). Use a human face only if it truly serves the story.\n"
        f"Channel: {n['channel_name']}, {n['tagline']} Audience: {niche.audience_text(n)}\n"
        f"Packaging rules: {niche.packaging_text(n)}\n"
        + ("Reviewer feedback to address:\n" + "\n".join(f"- {f}" for f in feedback) + "\n" if feedback else "")
        + f"\nTitle options: {json.dumps(titles)}\nThumbnail text the script suggested: {script.thumbnail_text}\n\n"
          f"Script (line number, [section], narration):\n{lines}")
    return llm.parse(system="You are a world-class YouTube thumbnail strategist for an evidence-led science channel. "
                            "Curiosity, never deception.", prompt=prompt, schema=ThumbPlan,
                     effort=cfg.settings["llm"]["judge_effort"], fake=lambda: _fake(cfg, script))


def select(cfg: Config, plan: ThumbPlan, titles: list[str], n_lines: int) -> dict:
    """Score, reject, rank and pick: {"concepts": [...], "recommended", "ab", "status"}. Indexes refer to concepts."""
    rows = []
    for i, c in enumerate(plan.concepts):
        problems = concept_problems(cfg, c, titles, n_lines)
        score = weighted(cfg, c)
        rows.append({"index": i, "approach": c.approach, "score": score, "band": band(cfg, score), "problems": problems,
                     "eligible": not problems and score >= spec(cfg)["min_score"], **c.model_dump()})
    ranked = sorted((r for r in rows if r["eligible"]), key=lambda r: r["score"], reverse=True)
    best = ranked[0] if ranked else None
    ab = []
    for r in ranked[1:]:
        if best and r["approach"] != best["approach"] and all(r["approach"] != x["approach"] for x in ab):
            ab.append(r)
        if len(ab) == 2:
            break
    return {"curiosity": plan.curiosity, "strongest_reveal": plan.strongest_reveal, "concepts": rows,
            "top3": [r["index"] for r in ranked[:3]], "recommended": best["index"] if best else None,
            "ab": [r["index"] for r in ab], "status": "ok" if best else "needs_rethink",
            "note": "Concept scores rank ideas; they are not CTR predictions and never override accuracy."}


def mobile_check(background: Path, text: str) -> dict:
    """How the rendered thumbnail reads at phone size: the text's height at 168 px wide and how dark the area behind
    it is (the text is white with a black outline)."""
    from .metadata import _fit_thumb_text
    if not text.strip():
        return {"text_px_at_mobile": None, "background_luminance": None, "ok": True, "note": "no text: the image carries it"}
    _, font = _fit_thumb_text(text.upper())
    cap = font.size * 0.72 * MOBILE_WIDTH / 1280
    with Image.open(background) as img:
        region = img.convert("L").resize((1280, 720)).crop((40, 50, 680, 520))
        lum = ImageStat.Stat(region).mean[0] / 255
    ok = cap >= MIN_MOBILE_TEXT_PX and lum <= 0.6
    return {"text_px_at_mobile": round(cap, 1), "background_luminance": round(lum, 2), "ok": ok,
            "note": "readable at phone size" if ok else
            ("text too small at phone size" if cap < MIN_MOBILE_TEXT_PX else "background behind the text is too bright")}


def ensure(cfg: Config, llm: LLM, script: Script, titles: list[str], d: Path, feedback: list[str] = ()) -> dict:
    """The plan for this script and these titles: cached in thumbnail_plan.json, re-planned when either changes or
    when there is reviewer feedback. Writes thumbnail_plan.md for you."""
    from . import script as script_stage
    from . import scorer
    path = d / "thumbnail_plan.json"
    key = script_stage.voice_hash(script) + "|" + "|".join(titles)
    cached = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    # A failed plan is saved for the report but never reused: the next call tries again (an outage is temporary).
    if cached and cached.get("key") == key and not feedback and cached.get("status") != "error":
        return cached
    n_lines = len(script.lines())
    plan, err = scorer.attempt(cfg, "Thumbnail plan", lambda: propose(cfg, llm, script, titles, feedback),
                               lambda p: plan_problems(cfg, p))
    if plan is None:
        result = {"key": key, "status": "error", "error": err, "concepts": [], "top3": [], "recommended": None, "ab": []}
    else:
        result = {"key": key, **select(cfg, plan, titles, n_lines)}
    d.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    write_report(cfg, result, titles, d / "thumbnail_plan.md")
    return result


def chosen_concepts(result: dict) -> list[dict]:
    """Recommended first, then the A/B alternatives: the thumbnails to render (thumb_1, thumb_2, thumb_3)."""
    by = {c["index"]: c for c in result.get("concepts", [])}
    picks = [result["recommended"]] + result.get("ab", []) if result.get("recommended") is not None else []
    picks += [i for i in result.get("top3", []) if i not in picks]   # fill to three with the next best usable ones
    return [by[i] for i in picks[:3] if i in by]


def background_for(d: Path, concept: dict, default: Path) -> Path:
    """The image made from this concept's prompt (thumb_concept_<n>.jpg, e.g. from Nano Banana Pro), else the
    default background."""
    made = d / f"thumb_concept_{concept['index'] + 1}.jpg"
    return made if made.exists() else default


def write_report(cfg: Config, r: dict, titles: list[str], path: Path) -> None:
    out = ["# Thumbnail plan", "", r.get("note", ""), ""]
    if r.get("status") == "error":
        path.write_text("\n".join(out + [f"**Not planned:** {r['error']}"]) + "\n", encoding="utf-8")
        return
    out += [f"**Central curiosity:** {r['curiosity']}", "", f"**Strongest visual reveal:** {r['strongest_reveal']}", "",
            f"**Titles:** {' / '.join(titles)}", "", "## Concepts", "",
            "| # | Approach | Score | Band | Text | Idea | Usable |", "|---|---|---|---|---|---|---|"]
    out += [f"| {c['index'] + 1} | {c['approach']} | {c['score']:g} | {c['band']} | {c['text'] or '(no text)'} | "
            f"{c['central_idea'][:90]} | {'yes' if c['eligible'] else 'NO: ' + '; '.join(c['problems'])[:120]} |"
            for c in r["concepts"]]
    out += ["", "**Top three:** " + ", ".join(f"#{i + 1}" for i in r["top3"]), ""]
    for c in r["concepts"]:
        tag = " (RECOMMENDED)" if c["index"] == r["recommended"] else (" (A/B alternative)" if c["index"] in r["ab"] else "")
        out += [f"## {c['index'] + 1}. {c['approach']}{tag}: {c['score']:g}/100", "",
                f"- Idea: {c['central_idea']}", f"- Subject: {c['subject']}", f"- Background: {c['background']}",
                f"- Camera: {c['camera']}", f"- Lighting: {c['lighting']}", f"- Trigger: {c['trigger']}",
                f"- Text: {c['text'] or '(none)'}", f"- Why click: {c['why_click']}", f"- With the title: {c['title_synergy']}",
                f"- Accuracy: lines {c['supported_by_lines']}; {'MISLEADING' if c['misleading'] else 'not misleading'}. {c['accuracy_note']}",
                "- Scores: " + ", ".join(f"{s['criterion']} {s['score']} ({s['reason']})" for s in c["scores"])]
        if tag:
            out += [f"- A/B hypothesis: {c['ab_hypothesis']} (tests: {c['ab_variable']})", "", "Image prompt:", "",
                    f"> {c['image_prompt']}", "", "Negative prompt:", "", f"> {c['negative_prompt']}",
                    "", f"Save the image as `thumb_concept_{c['index'] + 1}.jpg` in this folder to use it as this thumbnail's background."]
        out.append("")
    out += ["## A/B test", "", "Upload the recommended thumbnail, then add the A/B alternatives in YouTube Studio's Test & "
            "Compare. Judge on impressions, CTR, watch time and retention together, in similar traffic sources, and only "
            "after enough impressions to be conclusive. Results feed analytics (python -m ytauto report)."]
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def _fake(cfg: Config, script: Script) -> ThumbPlan:
    """DRY_RUN only: five distinct concepts so the flow runs end to end."""
    words = ["HIDDEN", "TOO SMALL", "IT CHANGED", "NOBODY SAW", ""]
    ideas = ["A dark lab with one glowing sample", "A tiny chip dwarfing a city skyline", "Rain falling upward over a field",
             "Cutaway of the seabed under a ship", "An empty street after the discovery"]
    return ThumbPlan(curiosity="Dry run.", strongest_reveal="line 1", concepts=[ThumbConcept(
        approach=a, central_idea=ideas[k], subject=a,
        background="dark", camera="wide", lighting="navy and yellow", trigger="curiosity", text=words[k], why_click="dry run",
        title_synergy="dry run", supported_by_lines=[0], misleading=False, accuracy_note="dry run",
        scores=[ThumbScore(criterion=c, score=8 - (k % 3), reason="dry run") for c in spec(cfg)["scoring"]],
        image_prompt=f"dry run {a}", negative_prompt=spec(cfg)["negative"], ab_hypothesis="dry run", ab_variable=a)
        for k, a in enumerate(spec(cfg)["approaches"])])

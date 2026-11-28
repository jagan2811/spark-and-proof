"""Script-aware visuals for AI clips: what the viewer must see comes from the script, never from a mood word.

    script + whole-video context
      -> scene card per line (subject, action, visual type, required and forbidden elements)
      -> prompt assembled in code, subject first, style last
      -> Gate 1: a reviewer that didn't write it scores the prompt against the narration and its neighbours,
         and code applies the thresholds and the drift-word rule        (repaired at most visuals.max_prompt_repairs times)
      -> NEEDED.md: you make the clip in Google Flow
      -> Gate 2: frames from the whole clip you saved, checked against the scene card before the clip is used
         (a rejected clip goes to ai_clips/rejected/ with the reason, and its next prompt carries that reason)

Every card, check and decision is appended to _review/visual_log.jsonl; nothing in it is overwritten.

Why this exists: the old prompt writer saw one sentence at a time ("The discovery changed everything") with no title,
topic or neighbouring lines, and was invited to use metaphors, so it reached for mountains, sunrises and forests.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from ..config import Config
from ..llm import LLM
from ..schemas import ClipCheck, PromptCheck, PromptChecks, SceneCard, SceneCards, Script, VideoContext

TYPES = ("literal", "explanatory", "metaphorical")
NOT_FILMABLE = "better as an explainer card"   # a Gate 1 reason that sends the line to a card, not to more repairs
DEFAULTS = {"min_relevance": 85, "min_subject": 8, "min_accuracy": 8, "max_prompt_repairs": 2, "max_clip_attempts": 3,
            "clip_frames": 6,
            # Gate 1 also asks whether a video model can render the prompt and whether the clip would show the line's
            # point; video #10 lost 44 Flow clips to prompts that were on-topic but not renderable.
            # point_visible under this sends a line to an explainer card. 4 (not 7): on video #10's re-plan a 7 turned
            # filmable lines (the opening find, a metal detectorist, a figurine) into cards; 0-3 means nothing to film.
            "min_renderable": 6, "min_point_visible": 4,
            # Lighting (2026-11-28): Gate 1's visibility score (0-10) and Gate 2's measured frame brightness (0-255).
            "min_visibility": 7, "min_clip_brightness": 25,
            # Clips listed in NEEDED.md at once until enough of them pass the clip check (see request_clips).
            "flow_pilot": 5, "pilot_pass_share": 0.5,
            # Gate 2's own pass mark for a finished clip, under the prompt's: on video #12 the clip check rejected 10
            # clips at relevance 70-74 with nothing else wrong, and all were kept by hand afterwards (wasted credits).
            "min_clip_relevance": 70,
            # What the video model got wrong before (Gate 2 findings). The planner avoids them and Gate 1 scores a
            # prompt that asks for one as hard to render. config/settings.yaml holds the channel's list.
            "render_risks": [],
            # Stock-footage tropes. In a prompt, any of these that neither the narration, its neighbours nor the video's
            # own context mentions is an unrelated element, whatever a reviewer says.
            "drift_words": ["mountain", "summit", "everest", "himalaya", "climber", "climbing", "peak", "cliff",
                            "sunrise", "sunset", "horizon", "fireworks", "confetti", "trophy", "podium", "medal",
                            "celebrate", "celebrating", "celebration", "cheering", "skyline", "cityscape", "futuristic city", "ocean wave", "beach",
                            "forest", "jungle", "desert", "waterfall", "galaxy", "nebula", "astronaut", "rocket launch",
                            "robot", "hologram", "lightning", "storm", "road", "path", "door", "maze", "bridge",
                            "puzzle", "chess", "hourglass"]}


def settings(cfg: Config) -> dict:
    return DEFAULTS | (cfg.settings.get("visuals") or {})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log(d: Path, **event) -> None:
    (d / "_review").mkdir(parents=True, exist_ok=True)
    with open(d / "_review" / "visual_log.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": _now(), **event}, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- the whole video

def context(cfg: Config, llm: LLM, script: Script, d: Path) -> VideoContext:
    """The video's subject, domain, entities, real objects and visual world, from the whole script. Cached per
    script version in _review/visual_context.json."""
    # "v2": contexts saved before `appearance` existed are planned again once, so a rare subject gets its description.
    key = hashlib.sha1(json.dumps(["v2", script.title] + [l.narration for l in script.lines()]).encode()).hexdigest()[:16]
    cache = d / "_review" / "visual_context.json"
    if cache.exists():
        saved = json.loads(cache.read_text(encoding="utf-8"))
        if saved.get("key") == key:
            return VideoContext.model_validate(saved["context"])
    text = "\n".join(f"[{s.heading}] " + " ".join(l.narration for l in s.lines) for s in script.sections)
    ctx = llm.parse(
        system="You are a documentary visual director. You read whole scripts before planning any shot.",
        prompt=("Read this whole documentary script and describe what it is visually about. main_subject and domain are "
                "the real subject (an AI research paper is 'AI research', not 'achievement'). entities: people, "
                "institutions, papers, products, species, missions it names. objects: real things that can be shown "
                "(instruments, hardware, documents, places). mechanisms: what it explains. visual_world: the "
                "environments that belong in this video. off_limits: stock tropes that would mislead here (for an AI "
                "paper: mountains, climbers, sunrises, celebrations, city skylines). appearance: if the main subject "
                "is a rare or specific object, artefact, species or machine that a text-to-video model may not know by "
                "name, describe how it looks in one or two plain sentences a model can draw from: shape, size against "
                "a hand or a person, material, colour, the features that make it what it is, and what it must not be "
                "confused with (e.g. 'not a gaming die'). Use only what the script says or what is well established; "
                "leave it empty for everyday subjects.\n\n"
                f"Title: {script.title}\n\n{text}"),
        schema=VideoContext, effort=cfg.settings["llm"]["judge_effort"], fake=lambda: _fake_context(script))
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"key": key, "context": ctx.model_dump()}, indent=1, ensure_ascii=False), encoding="utf-8")
    return ctx


def _ctx_text(ctx: VideoContext) -> str:
    return (f"Video: {ctx.topic}. Central question: {ctx.central_question}. Main subject: {ctx.main_subject} "
            f"({ctx.domain}). Names: {', '.join(ctx.entities)}. Real objects: {', '.join(ctx.objects)}. "
            f"Mechanisms: {', '.join(ctx.mechanisms)}. Places: {', '.join(ctx.locations)}. Visual world: "
            f"{ctx.visual_world} Off limits here: {', '.join(ctx.off_limits)}."
            + (f" What the main subject looks like: {ctx.appearance}" if ctx.appearance.strip() else ""))


def about_main_subject(card: SceneCard, ctx: VideoContext) -> bool:
    """Whether this scene shows the video's main subject (so its physical description goes into the prompt): the
    planner says so on the card. Word matching gave a shot of "Roman clay roof tile" the description of a Roman
    dodecahedron (video #10, line 63), so it is the planner's call, not a guess from shared words."""
    return bool(card.shows_main_subject) and bool(ctx.appearance.strip())


def _risks(cfg: Config) -> str:
    """The channel's visuals.render_risks as a block for the planner and the reviewer ("" when there are none)."""
    risks = [str(r).strip() for r in settings(cfg).get("render_risks") or [] if str(r).strip()]
    return ("Known failures of this video model (from clips the clip check rejected):\n"
            + "\n".join(f"- {r}" for r in risks) + "\n\n") if risks else ""


def neighbours(script: Script, i: int) -> dict:
    lines = script.lines()
    section = next(s.heading for s in script.sections if lines[i] in s.lines)
    return {"section": section, "before": lines[i - 1].narration if i > 0 else "",
            "now": lines[i].narration, "after": lines[i + 1].narration if i + 1 < len(lines) else ""}


# ---------------------------------------------------------------- Gate 0: the scene card, and the prompt built from it

def assemble(card: SceneCard, style: str, appearance: str = "") -> str:
    """The prompt, in a fixed order code controls: subject and action, what the subject looks like (the video's fixed
    description, for a rare subject), environment, required elements, lighting, camera, then the channel's style. The
    style can only ever come after the subject."""
    parts = [f"{card.main_subject.strip().rstrip('.')}: {card.action.strip().rstrip('.')}.",
             f"What it looks like: {appearance.strip().rstrip('.')}." if appearance.strip() else "",
             f"Setting: {card.environment.strip().rstrip('.')}." if card.environment.strip() else "",
             f"In frame: {', '.join(e.strip() for e in card.required_elements if e.strip())}." if card.required_elements else "",
             f"Lighting: {card.lighting.strip().rstrip('.')}." if card.lighting.strip() else "",
             f"Camera: {card.camera.strip().rstrip('.')}." if card.camera.strip() else "",
             f"Not in frame: {', '.join(e.strip() for e in card.forbidden_elements if e.strip())}." if card.forbidden_elements else "",
             style]
    return " ".join(p for p in parts if p)


def cards(cfg: Config, llm: LLM, script: Script, ctx: VideoContext, lines: list[int],
          feedback: dict[int, str] | None = None) -> dict[int, SceneCard]:
    """One scene card per line, written with the whole video's context, the line's section and the lines either side.
    `feedback` holds why an earlier prompt or clip for that line failed."""
    feedback = feedback or {}
    blocks = []
    for i in lines:
        n = neighbours(script, i)
        blocks.append(f"Line {i} [{n['section']}]\n  before: {n['before']}\n  THIS LINE: {n['now']}\n  after: {n['after']}"
                      + (f"\n  previous attempt failed: {feedback[i]}" if feedback.get(i) else ""))
    result = llm.parse(
        system="You are a documentary visual director for an evidence-led science channel. The script decides what the "
               "viewer sees; style only decides how.",
        prompt=("Plan an AI video clip for each line below. Read the line with its neighbours and the whole video's "
                "context, then fill a scene card:\n"
                "- main_subject: the real subject of THIS line, taken from the narration and the video context. Words "
                "like breakthrough, success, victory, progress, journey or discovery describe tone, never the subject: "
                "for 'the breakthrough changed how researchers train models', the subject is model training in an AI lab.\n"
                "- action: what the subject visibly does, as the narration describes it.\n"
                "- visual_type: literal (the real thing), explanatory (a grounded visualisation of something that can't "
                "be filmed: data flow, molecules, an orbit) or metaphorical. Use metaphorical ONLY when the narration "
                "itself uses that metaphor, and copy its words into metaphor_from_script; otherwise leave that empty.\n"
                "- environment: where, with the background details that place it; consistent with the scenes before and "
                "after (the same subject keeps the same look, setting and colours from one line to the next unless the "
                "narration moves on).\n"
                "- required_elements: 2-5 things that must be in frame. forbidden_elements: anything that would mislead "
                "here, starting with the video's off-limits list.\n"
                "- camera: the angle, where the subject sits in the frame, and one slow move.\n"
                "- lighting: where the light comes from and how it falls on the subject, so the subject is bright, "
                "clearly lit and fully visible, with realistic colour and open shadows. A dark place (deep sea, night, "
                "a dim room) is shown with the subject lit by its own lamps, a work light or a soft fill against darker "
                "surroundings, never as a silhouette or 'barely visible': darkness the narration states belongs in the "
                "background, not on the subject.\n"
                "- method: exactly 'flow' or 'graphic'. graphic ONLY for what a labelled diagram shows better than any "
                "picture: numbers to read, a size or count comparison, a map, a timeline, or a quotation to be read on "
                "screen (it becomes an explainer card, not a Flow clip). Everything else is flow, argument lines "
                "included: the narration makes the argument, the shot shows the object, place or work it is about.\n"
                "- shows_main_subject: true only if the video's main subject itself is in frame in this scene (then its "
                "fixed appearance is added to the prompt); false for scenes of other things, even ones found with it.\n"
                "Write for what a text-to-video model can render reliably: one clear subject and one simple action; "
                "no exact counts, sizes or comparisons the clip must get right, no absences to show, no maps with "
                "precise markers. If the subject is the video's main subject and the context gives its appearance, "
                "describe it that way, never by its name alone.\n"
                "No text, numbers, logos or real people's faces in frame; don't invent facts the script doesn't state.\n"
                "Plan around the known failures listed below: choose a simpler subject, or forbid the failure in the scene.\n\n"
                f"{_risks(cfg)}{_ctx_text(ctx)}\n\n" + "\n\n".join(blocks)),
        schema=SceneCards, effort=cfg.settings["llm"]["writer_effort"], fake=lambda: _fake_cards(lines, ctx))
    return {c.line: c.model_copy(update={"method": method_of(c)}) for c in result.cards if c.line in lines}


def method_of(card: SceneCard) -> str:
    """'graphic' or 'flow'. The model's answer isn't constrained (video #10's cards said 'video', 'ai_video'), so any
    mention of a graphic, diagram or card means graphic; everything else is a Flow clip."""
    m = (card.method or "").lower()
    return "graphic" if any(w in m for w in ("graphic", "diagram", "card", "chart", "map")) else "flow"


# ---------------------------------------------------------------- Gate 1: is the prompt about the narration?

def mentions(word: str, text: str) -> bool:
    """`word` as a whole word (plural allowed): "horizon" is not in "horizontal axes"."""
    return bool(re.search(rf"(?<![a-z]){re.escape(word.lower())}(?:s|es)?(?![a-z])", text.lower()))


def drift(prompt: str, script: Script, i: int, ctx: VideoContext | None, words: list[str]) -> list[str]:
    """Stock tropes in the prompt that nothing around this line, and nothing in the video, mentions."""
    n = neighbours(script, i)
    extra = [ctx.topic, ctx.main_subject, ctx.domain, ctx.visual_world, *ctx.entities, *ctx.objects, *ctx.mechanisms,
             *ctx.locations] if ctx else [script.title]
    grounded = " ".join([n["before"], n["now"], n["after"], *extra]).lower()
    body = prompt.lower().split(" not in frame:")[0]   # the forbidden list names tropes on purpose
    # So does a negation: "no holograms or on-screen interfaces" asks for none (every hand-written prompt of video #12
    # ended with it and was flagged for "hologram"). A phrase from no/not/without/never to the next comma or stop is
    # dropped before matching.
    body = re.sub(r"\b(?:no|not|without|never)\b[^.,;:!?]*", " ", body)
    return [w for w in words if mentions(w, body) and not mentions(w, grounded)]


def decide(cfg: Config, script: Script, ctx: VideoContext, card: SceneCard, prompt: str, check: PromptCheck | None) -> list[str]:
    """Why this prompt can't go to Flow; empty means approved. Code makes the decision, from the reviewer's scores and
    from rules a reviewer can't talk its way around."""
    s, i = settings(cfg), card.line
    if check is None:
        return ["the relevance review returned nothing for this line"]
    out = prompt_problems(cfg, script, ctx, i, prompt, check)
    if card.visual_type not in TYPES:
        out.append(f"unknown visual type {card.visual_type!r}")
    if card.visual_type == "metaphorical":
        quote = re.sub(r"\W+", " ", card.metaphor_from_script.lower()).strip()
        if len(quote.split()) < 2 or quote not in re.sub(r"\W+", " ", script.lines()[i].narration.lower()):
            out.append("a metaphor the narration doesn't use (metaphor_from_script must quote this line)")
    return out


def prompt_problems(cfg: Config, script: Script, ctx: VideoContext | None, i: int, prompt: str, check: PromptCheck) -> list[str]:
    """The Gate 1 rules for any prompt, however it was written: the reviewer's scores against the visuals minimums,
    what it found misleading or unrelated, and stock tropes nothing in the script mentions."""
    s = settings(cfg)
    out = score_problems(s, check)
    if check.misleading_elements:
        out.append(f"misleading: {', '.join(check.misleading_elements)}")
    if check.unrelated_elements:
        out.append(f"unrelated: {', '.join(check.unrelated_elements)}")
    if found := drift(prompt, script, i, ctx, s["drift_words"]):
        out.append(f"stock tropes nothing in the script mentions: {', '.join(found)}")
    return out


SCORE_PROBLEMS = ("relevance ", "subject match ", "scientific accuracy ", NOT_FILMABLE, "a video model can't render",
                  "lighting: ")


def score_problems(s: dict, check: PromptCheck) -> list[str]:
    """The problems that come from a reviewer score under a visuals.* minimum. Kept apart from decide() so a reused
    prompt is judged again against the minimums in force now, not the ones of the run that planned it."""
    out = []
    if check.overall_relevance < s["min_relevance"]:
        out.append(f"relevance {check.overall_relevance}/100 (needs {s['min_relevance']})")
    if check.subject_match < s["min_subject"]:
        out.append(f"subject match {check.subject_match}/10 (needs {s['min_subject']})")
    if check.scientific_accuracy < s["min_accuracy"]:
        out.append(f"scientific accuracy {check.scientific_accuracy}/10 (needs {s['min_accuracy']})")
    if check.point_visible < s["min_point_visible"]:
        out.append(f"{NOT_FILMABLE}: nothing in this line to film ({check.point_visible}/10)")
    if check.renderable < s["min_renderable"]:
        out.append(f"a video model can't render this reliably ({check.renderable}/10): describe the subject plainly, "
                   "one subject and one simple action, nothing exact to count or compare")
    if check.visibility < s["min_visibility"]:
        out.append(f"lighting: the subject won't be clearly visible ({check.visibility}/10): light it directly (its own "
                   "lamps, a work light or a soft fill), no silhouettes or near-darkness on the subject")
    return out


def review(cfg: Config, llm: LLM, script: Script, ctx: VideoContext, prompts: dict[int, str]) -> dict[int, PromptCheck]:
    blocks = []
    for i, p in prompts.items():
        n = neighbours(script, i)
        blocks.append(f"Line {i} [{n['section']}]\n  before: {n['before']}\n  THIS LINE: {n['now']}\n  after: {n['after']}\n"
                      f"  PROMPT: {p}")
    result = llm.parse(
        system="You check AI video prompts for a science documentary. You did not write them. A prompt that shares "
               "words with the narration but shows something else is not relevant.",
        prompt=("For each prompt, score 0-10: subject_match (does it show what THIS line is about?), action_match, "
                "context_match (does it belong in this video and next to the lines before and after?), "
                "scientific_accuracy (would a viewer learn anything false from it?), visual_clarity; "
                "renderable (could a text-to-video model render it faithfully in one 8-second shot? low for a rare "
                "object named but not described, exact counts, sizes or comparisons it must get right, an absence to "
                "show, maps with precise markers, readable text); point_visible (is there something real to film that "
                "this line is about, with the narration over it carrying the point? The narration does the explaining, "
                "so a shot of the object, place, person's work or event the line mentions scores high. Score 0-3 ONLY "
                "when the line is pure argument, a quotation or a statement about records with nothing to film, "
                "4-6 when the shot is loosely tied to the line, 7-10 when it shows what the line is about); "
                "visibility (will the subject be clearly lit and easy to see, with correct exposure? 0-4 for a "
                "silhouette, 'barely visible', near-darkness, heavy shadow on the subject, or a night, deep-sea or dark "
                "scene with no light named on the subject; 7-10 when the prompt lights the subject clearly, even "
                "against a dark background); "
                "overall_relevance 0-100. List unrelated_elements (objects, places or people the script doesn't call for) and "
                "misleading_elements (anything implying an event, result or place that isn't real). Ignore the channel "
                "style sentence at the end of each prompt and the 'Not in frame' list. Score renderable 5 or lower for a "
                "prompt that asks for any of the known failures listed below.\n\n"
                f"{_risks(cfg)}{_ctx_text(ctx)}\n\n" + "\n\n".join(blocks)),
        schema=PromptChecks, effort=cfg.settings["llm"]["judge_effort"], fake=lambda: _fake_checks(prompts))
    return {c.line: c for c in result.checks if c.line in prompts}


def plan_prompts(cfg: Config, llm: LLM, script: Script, lines: list[int], d: Path, style: str,
                 feedback: dict[int, str] | None = None, reuse: bool = True) -> dict[int, dict]:
    """Scene card, prompt and Gate 1 for each line, repaired up to visuals.max_prompt_repairs times. Returns
    {line: {"prompt", "card", "approved", "why", "attempts", "route"}}; a line still failing is not approved and says
    why. `route` is "flow" (a Flow clip), "graphic" (its point needs an explainer card, so no Flow credits are spent
    and no repairs are tried: no prompt makes a claim filmable) or "decide" (no prompt passed: yours to decide).
    `reuse=False` plans every line afresh instead of reusing its last outcome (a hand-written prompt being repaired)."""
    done = earlier_outcomes(d, script, lines, settings(cfg)) if reuse else {}
    todo, fb = [i for i in lines if i not in done], dict(feedback or {})
    if not todo:
        return done
    ctx = context(cfg, llm, script, d)
    for attempt in range(1 + int(settings(cfg)["max_prompt_repairs"])):
        if not todo:
            break
        planned = cards(cfg, llm, script, ctx, todo, fb)
        graphic = {i for i, c in planned.items() if c.method == "graphic"}
        prompts = {i: assemble(c, style, ctx.appearance if about_main_subject(c, ctx) else "")
                   for i, c in planned.items() if i not in graphic}
        checks = review(cfg, llm, script, ctx, prompts) if prompts else {}
        failed = []
        for i in todo:
            card = planned.get(i)
            if i in graphic:
                why = [f"{NOT_FILMABLE}: the scene plan says a diagram shows this line better than video"]
            elif card is None:
                why = ["no scene card was returned for this line"]
            else:
                why = decide(cfg, script, ctx, card, prompts[i], checks.get(i))
            log(d, kind="prompt", line=i, attempt=attempt + 1, card=card.model_dump() if card else None,
                prompt=prompts.get(i, ""), check=checks[i].model_dump() if i in checks else None, problems=why,
                narration=script.lines()[i].narration)
            route = _route(why)
            done[i] = {"prompt": prompts.get(i, ""), "card": card, "approved": not why, "why": why,
                       "attempts": attempt + 1, "route": route}
            if route == "decide":
                failed.append(i)
                fb[i] = "; ".join(why) + (f" (it was: {prompts[i][:200]})" if prompts.get(i) else "")
        todo = failed
    return done


def _route(why: list[str]) -> str:
    return "flow" if not why else "graphic" if any(w.startswith(NOT_FILMABLE) for w in why) else "decide"


def earlier_outcomes(d: Path, script: Script, lines: list[int], s: dict | None = None) -> dict[int, dict]:
    """The last planning outcome of each line (_review/visual_log.jsonl), reused instead of planned again: a ready
    prompt stays the same prompt, and a held line stays held for you, run after run. Re-planning every run cost Claude
    calls and gave different prompts and different held lines each time (video #10). A line is planned again only when
    a clip made from it was rejected after it was planned, or its narration changed. With the visuals settings `s`,
    the stored review scores are judged again against today's minimums (no Claude call), so changing
    visuals.min_relevance applies to prompts already planned."""
    f = d / "_review" / "visual_log.jsonl"
    if not f.exists():
        return {}
    last, rejected_at = {}, {}
    for raw in f.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if row.get("kind") == "prompt" and row.get("line") in lines:
            last[row["line"]] = row
        elif row.get("kind") == "clip" and row.get("problems"):
            rejected_at[row.get("line")] = row.get("at", "")
    out, narration = {}, [l.narration for l in script.lines()]
    for i, row in last.items():
        if rejected_at.get(i, "") >= row.get("at", "") or not row.get("card"):
            continue
        if row.get("narration") not in (None, narration[i]):   # rows before 2026-11-14 don't record it
            continue
        why = row.get("problems") or []
        if s and row.get("check"):
            try:
                scores = score_problems(s, PromptCheck(**row["check"]))
            except (TypeError, ValueError):   # a row from an older PromptCheck shape: keep what it recorded
                scores = None
            if scores is not None:
                why = [p for p in why if not p.startswith(SCORE_PROBLEMS)] + scores
        out[i] = {"prompt": row.get("prompt", ""), "card": SceneCard(**row["card"]), "approved": not why, "why": why,
                  "attempts": row.get("attempt", 1), "route": _route(why), "reused": True}
    return out


# ---------------------------------------------------------------- prompts written outside the planner

# "### Line 01 (00:00 - 00:08)" and "## Line 21.mp4" count from 1 (the creator's files); "## line_000.mp4" (NEEDED.md)
# counts from 0, like the clip files.
_HEADING = re.compile(r"^#{1,6}[ \t]*(?:line_(\d{3})\.mp4|line[ \t]+(\d{1,3}))\b", re.I)


def read_prompt_file(text: str) -> dict[int, str]:
    """{line, counted from 0: prompt} from a prompt file written by hand or in another chat. Each line's heading is
    followed by its prompt: the first ```text block under it, or else the first paragraph that isn't a note (one that
    starts with markup, such as *Narration:* or **Explainer card:**, or with "Narration:" or "Shows:"). Headings that
    name no line (sections, titles) end the previous line's part."""
    out: dict[int, str] = {}
    parts, at = [], None
    for raw in text.splitlines():
        if raw.lstrip().startswith("#"):
            if at is not None:
                parts.append((at, "\n".join(body)))
            m = _HEADING.match(raw.strip())
            at = (int(m[1]) if m[1] else int(m[2]) - 1) if m else None
            body = []
        elif at is not None:
            body.append(raw)
    if at is not None:
        parts.append((at, "\n".join(body)))
    for i, body in parts:
        fence = re.search(r"```[a-z]*\n(.*?)```", body, re.S)
        if fence:
            prompt = fence[1]
        else:
            paragraphs = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
            # Notes are not prompts: *Narration:*, **Explainer card, not a Flow clip:**, quotes, list items, "Shows: ..."
            prompt = next((p for p in paragraphs if not re.match(r"^([*_>-]|(narration|shows|note|visual|why)\b)", p, re.I)), "")
        prompt = " ".join(prompt.split())
        if prompt and i >= 0:
            out[i] = prompt
    return out


def check_prompts(cfg: Config, llm: LLM, script: Script, d: Path, prompts: dict[int, str], style: str) -> dict[int, dict]:
    """Gate 1 for prompts that didn't come from the planner (written by hand, in another chat, or edited), before any
    Flow credit is spent on them. Every prompt is scored against its line and its neighbours by the same reviewer and
    rules as a planned prompt (prompt_problems). A prompt that fails is repaired from a scene card that is told why it
    failed, up to visuals.max_prompt_repairs times; a line whose point no clip can show is marked for an explainer
    card. Video #12's 66 hand-written prompts never went through Gate 1, and the clip check rejected 37 of 72 clips.

    Returns {line: {"status": pass | repaired | card | held | unknown line, "prompt", "original", "why"}}. Passed and
    repaired prompts are recorded in ai_clips/prompts.json (and repaired ones' scene cards), which the clip check reads."""
    n_lines = len(script.lines())
    out = {i: {"status": "unknown line", "prompt": p, "original": p,
               "why": [f"the script has lines 1-{n_lines}; this file names line {i + 1}"]}
           for i, p in prompts.items() if not 0 <= i < n_lines}
    todo = {i: p for i, p in prompts.items() if 0 <= i < n_lines}
    if not todo:
        return out
    ctx = context(cfg, llm, script, d)
    checks = review(cfg, llm, script, ctx, todo)
    repair: dict[int, str] = {}
    for i, p in sorted(todo.items()):
        check = checks.get(i)
        why = prompt_problems(cfg, script, ctx, i, p, check) if check else ["the relevance review returned nothing for this line"]
        log(d, kind="prompt_file", line=i, prompt=p, check=check.model_dump() if check else None, problems=why,
            narration=script.lines()[i].narration)
        route = _route(why)
        out[i] = {"status": "pass" if route == "flow" else "card" if route == "graphic" else "held",
                  "prompt": p, "original": p, "why": why}
        if route == "decide":
            repair[i] = "; ".join(why) + f" (the prompt was: {p[:300]})"
    if repair:
        plans = plan_prompts(cfg, llm, script, sorted(repair), d, style, repair, reuse=False)
        for i, plan in plans.items():
            if plan["approved"]:
                out[i].update(status="repaired", prompt=plan["prompt"], card=plan["card"])
            elif plan.get("route") == "graphic":
                out[i].update(status="card", why=out[i]["why"] + plan["why"])
            else:
                out[i].update(why=out[i]["why"] + [f"repairs: {'; '.join(plan['why'])}"])
    _register(d, out)
    return out


def _register(d: Path, results: dict[int, dict]) -> None:
    """Records passed and repaired prompts where the clip check looks for them. A passed hand-written prompt replaces
    an older planned scene card for its line, so its clip is checked against the prompt it was made from."""
    ok = {i: r for i, r in results.items() if r["status"] in ("pass", "repaired")}
    if not ok:
        return
    (d / "ai_clips").mkdir(parents=True, exist_ok=True)
    store, cards_file = d / "ai_clips" / "prompts.json", d / "_review" / "scene_cards.json"
    known = json.loads(store.read_text(encoding="utf-8")) if store.exists() else {}
    cards_saved = json.loads(cards_file.read_text(encoding="utf-8")) if cards_file.exists() else {}
    for i, r in ok.items():
        key = f"line_{i:03d}"
        known[key] = r["prompt"]
        if r.get("card") is not None:
            cards_saved[key] = r["card"].model_dump()
        elif key in cards_saved:
            log(d, kind="scene_card_replaced", line=i, card=cards_saved.pop(key), by="hand-written prompt")
    store.write_text(json.dumps(known, indent=1, ensure_ascii=False), encoding="utf-8")
    cards_file.parent.mkdir(parents=True, exist_ok=True)
    cards_file.write_text(json.dumps(cards_saved, indent=1, ensure_ascii=False), encoding="utf-8")


def checked_report(script: Script, results: dict[int, dict], source: str) -> str:
    """CHECKED_PROMPTS.md: every prompt's verdict, in line order, with the prompt to use in Flow (lines counted from
    1, as in the creator's files, with the clip file name)."""
    lines, counts = script.lines(), {}
    for r in results.values():
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    order = ("pass", "repaired", "card", "held", "unknown line")
    doc = [f"# Checked prompts\n", f"Checked against the script: {source}. "
           + ", ".join(f"{counts[k]} {k}" for k in order if counts.get(k)) + ".\n",
           "Make in Flow only the lines marked READY. Each clip is still checked after you save it.\n"]
    label = {"pass": "READY (your prompt passed)", "repaired": "READY (repaired: your prompt failed the check)",
             "card": "EXPLAINER CARD (don't make in Flow)", "held": "HELD (no prompt passed: don't make in Flow as it is)",
             "unknown line": "NOT IN THE SCRIPT"}
    for i in sorted(results):
        r = results[i]
        doc.append(f"## Line {i + 1:02d} (line_{i:03d}.mp4): {label[r['status']]}\n")
        if 0 <= i < len(lines):
            doc.append(f"Narration: {lines[i].narration}\n")
        if r["status"] in ("pass", "repaired"):
            doc.append(f"```text\n{r['prompt']}\n```\n")
        if r["status"] != "pass":
            doc.append("Why: " + "; ".join(r["why"])[:900] + "\n")
            if r["status"] in ("repaired", "held"):
                doc.append(f"Your prompt was: {r['original']}\n")
    return "\n".join(doc)


# ---------------------------------------------------------------- NEEDED.md

def clip_record(d: Path) -> tuple[int, int]:
    """(clips that passed the clip check, clips it rejected) for this video so far."""
    passed_file, tries_file = d / "_review" / "clips_passed.json", d / "_review" / "clip_attempts.json"
    passed = len(json.loads(passed_file.read_text(encoding="utf-8"))) if passed_file.exists() else 0
    rejected = sum(json.loads(tries_file.read_text(encoding="utf-8")).values()) if tries_file.exists() else 0
    return passed, rejected


def batch(cfg: Config, d: Path, ready: list[int]) -> list[int]:
    """Which ready prompts to hand out now. Until visuals.flow_pilot clips of this video have been checked and at
    least visuals.pilot_pass_share of them passed, only a pilot batch: video #10 asked for 54 clips at once and the
    clip check rejected 51, so the whole approach is tried on a few lines before credits are spent on all of them."""
    s = settings(cfg)
    recent = recent_checks(d, 2 * int(s["flow_pilot"]))
    proven = len(recent) >= s["flow_pilot"] and sum(recent) >= s["pilot_pass_share"] * len(recent)
    return ready if proven else ready[:int(s["flow_pilot"])]


def recent_checks(d: Path, n: int) -> list[bool]:
    """Pass or fail of the last n clip checks (_review/visual_log.jsonl). Recent, not all-time: video #10's 54 old
    rejections would otherwise keep it on pilot batches for ever, however well its new clips do."""
    f = d / "_review" / "visual_log.jsonl"
    if not f.exists():
        return []
    checks = []
    for line in f.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("kind") == "clip":
            checks.append(not row.get("problems"))
    return checks[-n:]


def request_clips(cfg: Config, llm: LLM, script: Script, lines: list[int], d: Path, style: str) -> dict[int, dict]:
    """Writes ai_clips/NEEDED.md and records each listed line's card and approved prompt in ai_clips/prompts.json (what
    the clip is checked against later). Lines whose point a clip can't show get explainer cards instead (no Flow
    credits); lines whose prompt never passed Gate 1 are listed for you to decide, not as a ready prompt; and while the
    video hasn't shown that its clips pass, only a pilot batch of the ready prompts is listed (`batch`)."""
    clips = d / "ai_clips"
    clips.mkdir(parents=True, exist_ok=True)
    rejected = _rejections(d)
    plans = plan_prompts(cfg, llm, script, lines, d, style, {i: r for i, r in rejected.items() if i in lines})
    all_lines = script.lines()
    ready = [i for i in lines if plans[i]["approved"]]
    now = batch(cfg, d, ready)
    later = [i for i in ready if i not in now]
    to_card = [i for i in lines if plans[i].get("route") == "graphic"]
    carded = []
    if to_card and not cfg.dry_run:
        from . import graphics   # (lazy: graphics imports assets, which this module must not pull in at import)
        carded = graphics.add(cfg, llm, script, d, to_card)
    held = [i for i in lines if plans[i].get("route") == "decide"]

    from . import flow_credits
    ledger = flow_credits.summary(d)
    passed, failed = clip_record(d)
    doc = [f"# Clips to make in Google Flow now: {len(now)}\n",
           "Veo 3.1 Lite, 16:9, 8 seconds. Save each clip in this folder under its name. Every prompt below passed the "
           "relevance and renderability checks; each clip you save is checked before it is used. Make only the clips "
           "listed under a `line_NNN.mp4` heading: nothing else in this file is a prompt.\n",
           f"Flow credits for this video: {ledger['spent']} of {ledger['budget']} used. Clips checked so far: "
           f"{passed} passed, {failed} rejected.\n"]
    if later:
        doc.append(f"A pilot batch: {len(later)} more prompt(s) are ready and will be listed once enough of these clips "
                   "pass the check, so credits aren't spent on all of them before the approach is proven.\n")
    for i in now:
        c = plans[i]["card"]
        doc += [f"## line_{i:03d}.mp4\n", f"Narration: {all_lines[i].narration}\n",
                f"Shows: {c.main_subject} ({c.visual_type})" + (f"; previous clip rejected: {rejected[i]}" if i in rejected else "") + "\n",
                f"```text\n{plans[i]['prompt']}\n```\n"]
    if to_card:
        doc += ["## Explainer cards instead (don't make these in Flow)\n",
                "Their point is a claim, number, comparison or record that a clip can't show. "
                + (f"{len(carded)} now have an explainer card; " if carded else "")
                + "a card you'd rather replace can be edited in graphics.json.\n"]
        doc += [f"- line_{i:03d}: \"{all_lines[i].narration[:120]}\"" + (" (card added)" if i in carded else "") + "\n"
                for i in to_card]
    if held:
        doc += ["## Needs your decision (no prompt here: don't make these in Flow as they are)\n",
                "No prompt for these lines passed the checks after "
                f"{settings(cfg)['max_prompt_repairs']} repairs. Write one yourself, use an explainer card, or rewrite the "
                "line's visual note.\n"]
        doc += [f"- line_{i:03d}: \"{all_lines[i].narration[:120]}\". Last problems: {'; '.join(plans[i]['why'])[:300]}\n"
                for i in held]
    (clips / "NEEDED.md").write_text("\n".join(doc), encoding="utf-8")
    store, cards_file = clips / "prompts.json", d / "_review" / "scene_cards.json"
    known = json.loads(store.read_text(encoding="utf-8")) if store.exists() else {}
    known.update({f"line_{i:03d}": plans[i]["prompt"] for i in now})
    store.write_text(json.dumps(known, indent=1, ensure_ascii=False), encoding="utf-8")
    saved = json.loads(cards_file.read_text(encoding="utf-8")) if cards_file.exists() else {}
    saved.update({f"line_{i:03d}": plans[i]["card"].model_dump() for i in now})
    cards_file.parent.mkdir(parents=True, exist_ok=True)
    cards_file.write_text(json.dumps(saved, indent=1, ensure_ascii=False), encoding="utf-8")
    return plans


# ---------------------------------------------------------------- Gate 2: the clip that was actually made

def frames(clip: Path, out: Path, n: int) -> Path | None:
    """A contact sheet of n frames spread over the whole clip (start to end), or None if the file can't be read."""
    try:
        seconds = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                        str(clip)], capture_output=True, text=True, timeout=60).stdout.strip() or 0)
    except (ValueError, subprocess.SubprocessError):
        return None
    if seconds <= 0:
        return None
    shots = []
    for k in range(n):
        f = out.parent / f"{out.stem}_{k}.jpg"
        t = seconds * (k + 0.5) / n
        # Frame files are named by line, so a remade clip reuses the names: clear the old frame first, or a failed
        # extraction would show the judge the rejected clip's picture instead of this one's.
        f.unlink(missing_ok=True)
        try:
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", str(clip), "-frames:v", "1",
                            "-vf", "scale=480:-2", str(f)], capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            continue   # a frame that can't be read counts as missing (too few frames: the clip fails the check)
        if f.exists():
            shots.append(Image.open(f).convert("RGB"))
    if len(shots) < max(2, n // 2):
        return None
    w, h = shots[0].size
    cols = 3
    sheet = Image.new("RGB", (cols * w, ((len(shots) + cols - 1) // cols) * h), (0, 0, 0))
    for k, im in enumerate(shots):
        sheet.paste(im.resize((w, h)), ((k % cols) * w, (k // cols) * h))
    sheet.save(out, quality=88)
    return out


def check_clip(cfg: Config, llm: LLM, script: Script, i: int, clip: Path, card: dict | None, prompt: str, d: Path) -> list[str]:
    """Gate 2. Why this clip can't be used for line i; empty means accepted. An unreadable file is a failure, never
    a pass."""
    s = settings(cfg)
    work = d / "_review" / "clip_checks"
    work.mkdir(parents=True, exist_ok=True)
    sheet = frames(clip, work / f"{clip.stem}.jpg", int(s["clip_frames"]))
    if sheet is None:
        return ["the clip could not be read (missing, empty or broken file)"]
    n = neighbours(script, i)
    want = (f"Main subject: {card['main_subject']}. Action: {card['action']}. Must show: {', '.join(card['required_elements'])}. "
            f"Must not show: {', '.join(card['forbidden_elements'])}." if card else f"Made from this prompt: {prompt}")
    result = llm.parse(
        system="You check AI-generated clips for a science documentary. You did not make them.",
        prompt=("The image is a sheet of frames taken across the whole clip, in order. Check the clip against the line it "
                "plays under and the scene it was made for. Score 0-10: subject_visible, action_visible, "
                "elements_present, matches_narration, coherent (no glitches, melting or garbled objects, black blocks, "
                "objects appearing from nowhere); overall_relevance 0-100. List unrelated_elements, misleading_elements "
                "and defects, each with the frame where you see it: these are notes. Then blocking_problems: ONLY what "
                "makes this clip wrong for this line: it shows a different subject, it contradicts what the narration "
                "says, or a viewer would take away something false. Leave out minor imperfections, harmless props, and "
                "details a viewer wouldn't notice at normal speed; an empty list is the right answer for a usable clip.\n\n"
                f"Line {i} [{n['section']}]: {n['now']}\n(before: {n['before']} | after: {n['after']})\n{want}"),
        schema=ClipCheck, effort=cfg.settings["llm"]["judge_effort"], images=[sheet], fake=lambda: _fake_clip())
    out = []
    if result.overall_relevance < s["min_clip_relevance"]:
        out.append(f"relevance {result.overall_relevance}/100")
    if result.subject_visible < s["min_subject"]:
        out.append(f"subject visible {result.subject_visible}/10")
    if result.coherent < 7:
        out.append(f"visual defects ({'; '.join(result.defects) or 'incoherent'})")
    if result.blocking_problems:
        out.append(f"wrong for this line: {'; '.join(result.blocking_problems)}")
    # Measured, not judged: the mean brightness of the frames taken across the clip.
    light = brightness([work / f"{clip.stem}_{k}.jpg" for k in range(int(s["clip_frames"]))])
    if light is not None and light < s["min_clip_brightness"]:
        out.append(f"too dark: brightness {light:.0f}/255 (needs {s['min_clip_brightness']}); light the subject clearly")
    # The reviewer's notes never reject a clip on their own (video #10 lost 10 clips that passed every score to notes
    # such as "neutral museum-style prop, not a problem"); when it is rejected anyway, they tell the next prompt more.
    notes = [f"misleading: {', '.join(result.misleading_elements)}"] * bool(result.misleading_elements) \
        + [f"unrelated: {', '.join(result.unrelated_elements)}"] * bool(result.unrelated_elements)
    log(d, kind="clip", line=i, file=clip.name, check=result.model_dump(), problems=out, notes=notes,
        brightness=None if light is None else round(light, 1))
    return out + notes if out else []


def brightness(paths: list[Path]) -> float | None:
    """Mean brightness (0-255) of the frames that exist, or None when none does. On video #12, clips under 25 were
    near-silhouettes (the submarine barely visible); from about 30 up the subject was clear on a dark background."""
    from PIL import ImageStat
    values = [ImageStat.Stat(Image.open(p).convert("L")).mean[0] for p in paths if p.exists()]
    return sum(values) / len(values) if values else None


def _sha(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _rejections(d: Path) -> dict[int, str]:
    f = d / "_review" / "clip_rejections.json"
    return {int(k): v for k, v in json.loads(f.read_text(encoding="utf-8")).items()} if f.exists() else {}


def check_new_clips(cfg: Config, llm: LLM, script: Script, d: Path) -> dict[int, str]:
    """Gate 2 for every clip in ai_clips/ not checked before (by content, so a checked clip is never checked or remade
    again). A rejected clip moves to ai_clips/rejected/ with its reason, so the line asks for a new clip whose prompt
    says what went wrong. After visuals.max_clip_attempts rejections for one line, the clip is kept and left to you.
    A passed clip is checked again when the narration it passed for has changed (_review/clips_passed_for.json):
    video #12's fact fixes reworded 25 lines after their clips had passed, and nothing re-checked them. A clip that
    passed before this record existed takes today's wording as its baseline. Returns {line: reason} for the clips
    rejected now."""
    clips = d / "ai_clips"
    if not clips.exists() or cfg.dry_run:
        return {}
    passed_file, tries_file = d / "_review" / "clips_passed.json", d / "_review" / "clip_rejections.json"
    passed = set(json.loads(passed_file.read_text(encoding="utf-8"))) if passed_file.exists() else set()
    for_file = d / "_review" / "clips_passed_for.json"   # {clip sha: the narration it passed for}
    passed_for = json.loads(for_file.read_text(encoding="utf-8")) if for_file.exists() else {}
    rejected_now, history = {}, _rejections(d)
    counts = json.loads((d / "_review" / "clip_attempts.json").read_text(encoding="utf-8")) if (d / "_review" / "clip_attempts.json").exists() else {}
    prompts = json.loads((clips / "prompts.json").read_text(encoding="utf-8")) if (clips / "prompts.json").exists() else {}
    cards_file = d / "_review" / "scene_cards.json"
    known_cards = json.loads(cards_file.read_text(encoding="utf-8")) if cards_file.exists() else {}
    n_lines = len(script.lines())
    for f in sorted(clips.glob("line_*.mp4")):
        m = re.match(r"line_(\d{3})\.mp4$", f.name)
        if not m or int(m[1]) >= n_lines:
            continue
        i, sha = int(m[1]), _sha(f)
        now = script.lines()[i].narration
        recheck = sha in passed
        if recheck:
            if passed_for.setdefault(sha, now) == now:   # unchanged (or no record yet: today's wording is the baseline)
                continue
            log(d, kind="clip_recheck", line=i, file=f.name, passed_for=passed_for[sha], narration=now)
        key = f"line_{i:03d}"
        why = check_clip(cfg, llm, script, i, f, known_cards.get(key), prompts.get(key, script.lines()[i].visual), d)
        if not why:
            passed.add(sha)
            passed_for[sha] = now
            continue
        passed.discard(sha)
        passed_for.pop(sha, None)
        counts[key] = counts.get(key, 0) + 1
        if counts[key] >= int(settings(cfg)["max_clip_attempts"]):
            passed.add(sha)   # kept: three clips for this line failed, so a person decides (the footage review still sees it)
            passed_for[sha] = now
            log(d, kind="clip_kept_for_human", line=i, file=f.name, problems=why, attempts=counts[key])
            continue
        (clips / "rejected").mkdir(exist_ok=True)
        target = clips / "rejected" / f"{f.stem}_{counts[key]}.mp4"
        shutil.move(str(f), str(target))
        if not recheck:   # a clip that fitted the old wording wasn't wasted: its credits stay recorded as used
            from . import flow_credits
            flow_credits.mark_rejected(d, i)
        rejected_now[i] = history[i] = ("the line was reworded after this clip passed; " if recheck else "") + "; ".join(why)
    passed_file.write_text(json.dumps(sorted(passed)), encoding="utf-8")
    for_file.write_text(json.dumps(passed_for, indent=1, ensure_ascii=False), encoding="utf-8")
    tries_file.write_text(json.dumps({str(k): v for k, v in history.items()}, indent=1, ensure_ascii=False), encoding="utf-8")
    (d / "_review" / "clip_attempts.json").write_text(json.dumps(counts, indent=1), encoding="utf-8")
    return rejected_now


# ---------------------------------------------------------------- dry run

def _fake_context(script: Script) -> VideoContext:
    return VideoContext(topic=script.title, central_question=script.title, main_subject=script.title, domain="science",
                        entities=[], objects=["laboratory"], mechanisms=[], locations=[], visual_world="a research laboratory",
                        off_limits=["mountains", "celebrations"])


def _fake_cards(lines: list[int], ctx: VideoContext) -> SceneCards:
    return SceneCards(cards=[SceneCard(line=i, scene_purpose="explain", main_subject=ctx.main_subject or "the subject",
                                       action="shown in detail", visual_type="literal", metaphor_from_script="",
                                       environment="a research laboratory", required_elements=["laboratory bench"],
                                       forbidden_elements=list(ctx.off_limits), camera="slow push-in", method="flow",
                                       shows_main_subject=False, lighting="soft, even daylight on the bench")
                             for i in lines])


def _fake_checks(prompts: dict[int, str]) -> PromptChecks:
    return PromptChecks(checks=[PromptCheck(line=i, subject_match=9, action_match=9, context_match=9, scientific_accuracy=9,
                                            visual_clarity=9, overall_relevance=90, renderable=9, point_visible=9,
                                            visibility=9,
                                            unrelated_elements=[], misleading_elements=[], reason="dry run") for i in prompts])


def _fake_clip() -> ClipCheck:
    return ClipCheck(subject_visible=9, action_visible=9, elements_present=9, matches_narration=9, coherent=9,
                     overall_relevance=90, unrelated_elements=[], misleading_elements=[], defects=[], blocking_problems=[],
                     reason="dry run")

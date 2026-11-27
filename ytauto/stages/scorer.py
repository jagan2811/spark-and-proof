"""Stage 3: script scoring and the bounded improve loop.

Two scores, never mixed:
- Script quality (0-100): the 8-criterion rubric in config/scoring_rubric.yaml, judged by Claude over several
  independent runs. Only this score counts towards approval.
- Topic potential (0-100): computed in code from the idea's research data (competitor outlier ratios, views of the
  research videos, how recent they are). Shown beside the quality score; parts with no data are "unknown".

Checks report problems instead of raising, and an AI evaluation that errors or answers incompletely is retried and
then recorded as a failure, never as a pass. `approval()` is the one condition used by the rewrite loop and by the
final status: a script is SCRIPT_READY only when it returns nothing.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import math
import re
from datetime import date, datetime
from pathlib import Path
from statistics import mean, median, pstdev
from typing import Callable, TypeVar

from pydantic import ValidationError

from .. import log, niche
from ..config import Config
from ..db import DB, Status
from ..llm import LLM, LLMError
from ..schemas import (CLAIM_STATUSES, Brief, ClaimVerification, CriterionScore, CuriosityCheck, JudgedCriterion,
                       Judgement, PackagingReview, PackagingScore, RetentionAudit, ScoreCard, Script, Segment,
                       VerifiedClaim)
from . import analytics
from . import brief as brief_stage
from . import research
from . import script as script_stage

T = TypeVar("T")

SCORING_DEFAULTS = {"script_threshold": 70, "max_attempts": 3, "max_total_rewrites": 6, "min_gain": 2, "patience": 1,
                    "regression": 2, "improve_below": 7, "polish_rounds": 0, "judge_retries": 1, "disagreement": 3,
                    "tiebreak": True, "packaging_min": 6, "dramatize": False, "blocking_rules": ["length"],
                    # 7 = publishable. These four must each reach it; the others only count through the total.
                    "criterion_minimums": {"hook": 7, "storytelling": 7, "curiosity_retention": 7, "payoff_ending": 7}}
# The script improvement state machine (logged as script_state events; the video's own status stays the DB's).
GENERATED, EVALUATED, REVISION_REQUIRED, REWRITTEN, REEVALUATED, APPROVED, NEEDS_HUMAN_REVIEW = (
    "GENERATED", "EVALUATED", "REVISION_REQUIRED", "REWRITTEN", "REEVALUATED", "APPROVED", "NEEDS_HUMAN_REVIEW")
REWRITE_LABELS = ("rewrite", "polish", "dramatize", "virality revision")   # version labels that count as a rewrite
RULE_DEFAULTS = {"length_range": [0.75, 1.2], "first_line_words": 20, "max_line_words": 45, "visual_words": [2, 12],
                 "label_words": 6, "min_sections": 4, "repeat_similarity": 0.85, "min_sources": 3,
                 "title_max_chars": 60, "thumbnail_max_words": 5, "segment_seconds": [15, 30],
                 # Writing habits (config/style_guide.md, "Banned habits"), checked in code so judges can't drift on them.
                 "banned_phrases": ["imagine a world", "in today's world", "delve", "dive into", "dive deep", "buckle up",
                                    "game-changer", "game changer", "mind-blowing", "mind blowing", "unlock the secrets",
                                    "tapestry", "a testament to", "in conclusion", "stay tuned", "without further ado",
                                    "the answer may surprise you", "you won't believe", "let's explore", "let's dive",
                                    # roadmap lines: retention fell at exactly these lines in videos #1 and #2
                                    "by the end, you'll", "by the end you'll", "by the end of this video",
                                    "in this video, we'll", "in this video we'll"],
                 "formula_transitions": ["here's the twist", "but here's the thing", "this is where it gets interesting",
                                         "and this is where", "but that's not all", "but wait"],
                 "max_formula_uses": 2,          # each formula transition at most this many times
                 "max_same_opening": 3,          # lines in a row that start with the same two words
                 "max_question_share": 0.2,      # share of lines that are questions
                 "max_visual_reuse": 3,          # the same visual note on more lines than this
                 "max_attributions": 2}          # attribution phrases in one line ("according to", "said", ...)
FORMAT_DEFAULTS = {"words_per_minute": 145, "target_minutes": 12, "hook_max_words": 45,
                   "first_heading": "The Spark", "last_heading": "The Proof"}
# Delivery speed per pace mark, as voice.PACE_SPEED (copied: importing voice would load the TTS stack).
PACE_SPEED = {"slow": 0.9, "normal": 1.0, "fast": 1.07}
DEFAULT_PAUSE = 0.3   # the pause words_per_minute was measured with
# Rewrite priority: structure and facts first, then the creative criteria in this order.
PRIORITY = ("hook", "storytelling", "curiosity_retention", "information_value", "emotional_engagement",
            "originality", "visual_storytelling", "payoff_ending")
TITLE_DIMS = ("curiosity", "clarity", "audience_relevance", "specificity", "emotional_appeal", "accuracy", "click_appeal")
THUMB_DIMS = ("message_clarity", "curiosity", "readability", "simplicity", "visual_concept", "emotional_appeal")
CURIOSITY_QUESTIONS = ("Does the opening make viewers curious enough to continue?",
                       "Does every section give viewers a reason to keep watching?",
                       "Are there enough surprising discoveries and interesting revelations?",
                       "Does the script avoid boring or repetitive explanations?",
                       "Are curiosity gaps resolved with satisfying answers?",
                       "Does the ending leave a memorable impression?")
SEGMENT_SIGNALS = ("curiosity", "new_information", "surprise", "emotion", "pattern_interrupt", "progression",
                   "density", "visual")


# ---------------------------------------------------------------- configuration

def scoring(cfg: Config) -> dict:
    """settings.yaml `scoring`, with defaults for anything missing. judge_runs falls back to llm.judge_runs."""
    s = SCORING_DEFAULTS | (cfg.settings.get("scoring") or {})
    s.setdefault("judge_runs", (cfg.settings.get("llm") or {}).get("judge_runs", 2))
    s["rules"] = RULE_DEFAULTS | (s.get("rules") or {})
    return s


def fmt(cfg: Config) -> dict:
    """The niche format, with the storytelling headings and the narration pace (measured once known)."""
    st = cfg.niche.get("storytelling") or {}
    w = niche.word_targets(cfg) if cfg.niche.get("format") else {}
    return FORMAT_DEFAULTS | (cfg.niche.get("format") or {}) | {
        k: v for k, v in (("first_heading", st.get("first_heading")), ("last_heading", st.get("last_heading")),
                          ("words_per_minute", w.get("wpm"))) if v}


def llm_criteria(cfg: Config) -> dict:
    return dict(cfg.rubric["criteria"])


def _effort(cfg: Config) -> str:
    return (cfg.settings.get("llm") or {}).get("judge_effort", "medium")


JUDGE_VERSION = 1   # raise when judge_once's instructions change, so earlier judgements are no longer reused


def judge_key(cfg: Config) -> str:
    """Everything a judgement depends on apart from the script: the rubric, the style guide, the channel text the judge
    reads, the model, effort and number of runs. Two judgements with the same key and the same script are comparable."""
    llm = cfg.settings.get("llm") or {}
    parts = [JUDGE_VERSION, llm_criteria(cfg), niche.style_guide(), cfg.niche.get("channel_name"),
             niche.positioning_text(cfg.niche), niche.audience_text(cfg.niche), llm.get("provider"), llm.get("model"),
             _effort(cfg), scoring(cfg)["judge_runs"], scoring(cfg)["tiebreak"], scoring(cfg)["disagreement"]]
    return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:16]


def earlier_judgement(cfg: Config, db: DB, video_id: int, script: Script) -> Judgement | None:
    """The judgement this exact script already received for this video under the same judge (judge_key), or None.
    Judges are noisy: video #10's first draft scored 73.2, then 70.0 when the same text was judged again in the next
    run, and the lower number replaced the stored score although nothing had changed. Reusing the judgement means an
    unchanged script keeps its score, and costs no Claude call."""
    key, fp = judge_key(cfg), _fingerprint(script)
    for row in reversed(db.script_versions(video_id)):
        card = row["score_card"]
        if card.get("judge_key") != key or card.get("fingerprint") != fp or card.get("failures"):
            continue
        try:
            judged = Judgement.model_validate(card)
        except ValidationError:
            continue
        if not judged.failure and judged.scores:
            return judged
    return None


# ---------------------------------------------------------------- structure (code checks)

def _lines_text(idx: list[int]) -> str:
    return ", ".join(map(str, idx[:8])) + (" and more" if len(idx) > 8 else "")


def _words(text: str) -> int:
    return len((text or "").split())


def _repeats(lines: list, similar: float) -> list[int]:
    """Lines (6+ words) that repeat an earlier line almost word for word."""
    seen, out = [], []
    for i, l in enumerate(lines):
        text = " ".join(re.findall(r"[a-z0-9']+", (l.narration or "").lower()))
        if len(text.split()) >= 6 and any(difflib.SequenceMatcher(None, text, t).ratio() >= similar for t in seen):
            out.append(i)
        seen.append(text)
    return out


ATTRIBUTION = re.compile(r"\baccording to\b|\b(?:said|says|told|wrote|writes|reported|reports|argued|warned|noted|added)\b|"
                         r"\bwithout (?:having )?(?:confirm|verif)\w*|\bfirsthand\b|\bin (?:his|her|their) words\b")


def _habits(r: dict, lines: list) -> list[tuple[str, str]]:
    """The style guide's banned habits, as (rule, message) naming lines: stock AI phrases, formula transitions used
    again and again, runs of lines opening the same way, too many questions, the same visual note everywhere. Plain
    text checks, so they never waver between rounds the way a judge can."""
    out = []
    low = [(l.narration or "").lower() for l in lines]
    hits = [f"lines {_lines_text(at)} \"{phrase}\"" for phrase in r["banned_phrases"]
            if (at := [i for i, t in enumerate(low) if re.search(rf"(?<![a-z]){re.escape(phrase.lower())}", t)])]
    if hits:
        out.append(("banned_phrases", f"Stock phrases the style guide bans: {'; '.join(hits)}. Say each plainly."))
    for phrase in r["formula_transitions"]:
        at = [i for i, t in enumerate(low) if phrase in t]
        if len(at) > r["max_formula_uses"]:
            out.append(("transitions", f"Lines {_lines_text(at)}: \"{phrase}\" is used {len(at)} times; make each "
                                       "transition come from the story instead."))
    run, start = 1, 0
    openings = [" ".join(re.findall(r"[a-z']+", t)[:2]) for t in low]
    for i in range(1, len(openings) + 1):
        if i < len(openings) and openings[i] and openings[i] == openings[i - 1]:
            run += 1
            continue
        if run >= r["max_same_opening"]:
            out.append(("openings", f"Lines {_lines_text(list(range(start, start + run)))}: {run} lines in a row start "
                                    f"\"{openings[start]}...\"; vary how sentences begin."))
        run, start = 1, i
    questions = [i for i, l in enumerate(lines) if (l.narration or "").rstrip().rstrip('"\'').endswith("?")]
    if lines and len(questions) > max(3, r["max_question_share"] * len(lines)):
        out.append(("questions", f"{len(questions)} of {len(lines)} lines are questions (lines {_lines_text(questions[:12])}"
                                 f"{'...' if len(questions) > 12 else ''}); keep the ones that sharpen the mystery and "
                                 "turn the rest into statements."))
    from .visual_plan import DEFAULTS as VISUAL_DEFAULTS, mentions
    tropes = []
    for i, l in enumerate(lines):
        near = " ".join(low[max(0, i - 1):i + 2])
        if [w for w in r.get("drift_words", VISUAL_DEFAULTS["drift_words"])
                if mentions(w, l.visual or "") and not mentions(w, near)]:
            tropes.append(i)
    if tropes:
        out.append(("visual_tropes", f"Lines {_lines_text(tropes)}: the visual note is a mood shot (mountain, sunrise, "
                                     "forest, road...) the narration doesn't mention; show the line's real subject."))
    stacked = [i for i, t in enumerate(low) if len(ATTRIBUTION.findall(t)) > r["max_attributions"]]
    if stacked:
        out.append(("attributions", f"Lines {_lines_text(stacked)}: the sourcing is stacked in one sentence; attribute "
                                    "once at the start and move the rest on screen or to the description."))
    visuals: dict[str, list[int]] = {}
    for i, l in enumerate(lines):
        if (v := " ".join((l.visual or "").lower().split())):
            visuals.setdefault(v, []).append(i)
    for v, at in visuals.items():
        if len(at) > r["max_visual_reuse"]:
            out.append(("visual_repeats", f"Lines {_lines_text(at)}: the same visual note \"{v}\" {len(at)} times; give "
                                          "each line something specific to show."))
    return out


def check_structure(cfg: Config, script: Script) -> list[tuple[str, str, str]]:
    """Every rule code can check, as (kind, rule, message). kind is "mandatory" (always blocks approval) or
    "editorial" (configurable in scoring.rules; blocks only if listed in scoring.blocking_rules). Never raises on an
    empty or half-filled script."""
    s, f = scoring(cfg), fmt(cfg)
    r = s["rules"]
    out: list[tuple[str, str, str]] = []

    def mandatory(rule: str, msg: str) -> None:
        out.append(("mandatory", rule, msg))

    def editorial(rule: str, msg: str) -> None:
        out.append(("editorial", rule, msg))

    outro = (cfg.niche.get("signature_outro") or "").strip()
    if not outro:
        mandatory("config", "niche.yaml has no signature_outro, so the channel ending can't be checked.")
    sections = script.sections or []
    if not sections:
        mandatory("sections", "The script has no sections.")
    empty = [i for i, sec in enumerate(sections) if not sec.lines]
    if empty:
        mandatory("sections", f"Sections {_lines_text(empty)} have no lines.")
    if sections and (sections[0].heading != f["first_heading"] or sections[-1].heading != f["last_heading"]):
        mandatory("headings", f'The first section must be "{f["first_heading"]}" and the last "{f["last_heading"]}".')
    lines = script.lines()
    if sections and not lines:
        mandatory("narration", "The script has no lines.")
    for idx, msg in (([i for i, l in enumerate(lines) if not (l.narration or "").strip()], "have no narration"),
                     ([i for i, l in enumerate(lines) if not (l.visual or "").strip()], "missing a visual note")):
        if idx:
            mandatory("narration" if "narration" in msg else "visuals", f"Lines {_lines_text(idx)}: {msg}.")
    if outro and lines and (lines[-1].narration.strip() != outro or sum(l.narration.strip() == outro for l in lines) != 1):
        mandatory("outro", "The channel outro must be the last line, once.")
    if len(script.sources or []) < r["min_sources"]:
        mandatory("sources", f"Only {len(script.sources or [])} sources listed; list at least {r['min_sources']}, "
                             "one for every factual claim.")
    if not (script.title or "").strip():
        mandatory("title", "The script has no title.")
    all_text = " ".join([script.title or "", script.thumbnail_text or ""] + [f"{l.narration} {l.on_screen_text}" for l in lines])
    for name in niche.red_lines(all_text):
        mandatory("editorial", f"Contains {name}, which the channel never publishes (config/niche.yaml).")
    for p in niche.brand_problems(cfg.niche, all_text):
        mandatory("brand", f"Brand: {p}.")
    for p in niche.source_problems(script.sources or []):
        mandatory("sources", f"Sources: {p}.")
    for p in niche.preprint_problems(script.sources or [], script.narration()):
        mandatory("preprint", f"{p}.")
    cta = [i for i, l in enumerate(lines) if "subscribe" in (l.narration or "").lower() and l.narration.strip() != outro]
    if cta:
        mandatory("outro", f"Lines {_lines_text(cta)}: the subscribe ask belongs only in the outro.")
    if sections and sections[-1].lines and len(sections[-1].lines) < 2:
        mandatory("outro", "The last section needs its own closing thought before the outro.")

    wpm = f["words_per_minute"]
    words = _words(script.narration())
    lo, hi = (round(f["min_minutes"] * wpm), round(f["max_minutes"] * wpm)) if f.get("min_minutes") and f.get("max_minutes") \
        else (int(r["length_range"][0] * f["target_minutes"] * wpm), int(r["length_range"][1] * f["target_minutes"] * wpm))
    if lines and not lo <= words <= hi:
        editorial("length", f"Length is {words} words (about {words / wpm:.1f} min); aim for {lo}-{hi} "
                            f"({f.get('min_minutes', '?')}-{f.get('max_minutes', '?')} min at {wpm:g} wpm).")
    hook = sections[0].lines if sections else []
    hook_words = sum(_words(l.narration) for l in hook)
    if hook_words > f["hook_max_words"]:
        editorial("hook_length", f"Hook is {hook_words} words; cut it to at most {f['hook_max_words']}.")
    if hook and _words(hook[0].narration) > r["first_line_words"]:
        editorial("first_line", "Line 0 runs past the first 5-10 seconds; open with a shorter, sharper line.")
    if sections and len(sections) < r["min_sections"]:
        editorial("sections", f"Use at least {r['min_sections']} sections.")
    for rule, msg in _habits(r, lines):
        editorial(rule, msg)
    vw = r["visual_words"]
    for rule, idx, msg in (
        ("line_length", [i for i, l in enumerate(lines) if _words(l.narration) > r["max_line_words"]],
         f"over {r['max_line_words']} words: split them"),
        ("visual_length", [i for i, l in enumerate(lines) if l.visual.strip() and not vw[0] <= _words(l.visual) <= vw[1]],
         f"visual notes outside {vw[0]}-{vw[1]} words"),
        ("label_length", [i for i, l in enumerate(lines) if _words(l.on_screen_text) > r["label_words"]],
         f"on-screen text over {r['label_words']} words"),
        ("repeats", _repeats(lines, r["repeat_similarity"]), "repeating an earlier line almost word for word: cut or change them"),
    ):
        if idx:
            editorial(rule, f"Lines {_lines_text(idx)}: {msg}.")
    if len(script.title or "") > r["title_max_chars"]:
        editorial("title_length", f"Title is {len(script.title)} characters; keep it under {r['title_max_chars']}.")
    if _words(script.thumbnail_text) > r["thumbnail_max_words"]:
        editorial("thumbnail_words", f"Thumbnail text is over {r['thumbnail_max_words']} words.")
    return out


def validate(cfg: Config, script: Script) -> list[str]:
    """Every broken code rule as a message naming the lines to fix (mandatory first)."""
    found = check_structure(cfg, script)
    return [m for k, _, m in found if k == "mandatory"] + [m for k, _, m in found if k == "editorial"]


structural_issues = validate   # the name the rest of the pipeline uses


def blocking_structure(cfg: Config, script: Script) -> list[str]:
    """The structural problems that stop approval: all mandatory ones plus the editorial rules in blocking_rules."""
    blocks = set(scoring(cfg)["blocking_rules"] or [])
    return [m for k, rule, m in check_structure(cfg, script) if k == "mandatory" or rule in blocks]


# ---------------------------------------------------------------- timeline and segments

def line_seconds(cfg: Config, line) -> float:
    """Estimated delivery time of one line: words at the channel's measured pace (which already includes a normal
    pause), slowed or sped by the line's pace mark, plus any pause longer or shorter than normal."""
    wpm = fmt(cfg)["words_per_minute"] or FORMAT_DEFAULTS["words_per_minute"]
    spoken = _words(line.narration) * 60 / wpm / PACE_SPEED.get(line.pace, 1.0)
    return max(0.0, spoken + (line.pause_after - DEFAULT_PAUSE))


def timeline(cfg: Config, script: Script, starts: list[float] | None = None) -> list[float]:
    """Start of every line in seconds. Pass `starts` (measured from the recorded voice) to use real timing;
    otherwise this is an estimate and is labelled so wherever it is shown."""
    lines = script.lines()
    if starts and len(starts) == len(lines):
        return list(starts)
    t, out = 0.0, []
    for l in lines:
        out.append(t)
        t += line_seconds(cfg, l)
    return out


def duration(cfg: Config, script: Script) -> float:
    lines = script.lines()
    return (timeline(cfg, script)[-1] + line_seconds(cfg, lines[-1])) if lines else 0.0


def segments(cfg: Config, script: Script) -> list[tuple[int, int, float, float]]:
    """The script cut into stretches of about 15-30 seconds: (first line, last line, start s, end s)."""
    lo, hi = scoring(cfg)["rules"]["segment_seconds"]
    lines, starts = script.lines(), timeline(cfg, script)
    out, first = [], 0
    for i, l in enumerate(lines):
        end = starts[i] + line_seconds(cfg, l)
        span = end - starts[first]
        nxt = line_seconds(cfg, lines[i + 1]) if i + 1 < len(lines) else 0
        if i == len(lines) - 1 or span >= hi or (span >= lo and span + nxt > hi):
            out.append((first, i, starts[first], end))
            first = i + 1
    outro = (cfg.niche.get("signature_outro") or "").strip()
    if len(out) > 1 and out[-1][0] == out[-1][1] and lines[-1].narration.strip() == outro:   # the outro alone isn't a segment
        out[-2:] = [(out[-2][0], out[-1][1], out[-2][2], out[-1][3])]
    return out


def _mmss(t: float) -> str:
    return f"{int(t) // 60}:{int(t) % 60:02d}"


# ---------------------------------------------------------------- AI evaluations: one retry policy for all

def attempt(cfg: Config, name: str, call: Callable[[], T], problems: Callable[[T], list[str]] | None = None,
            retries: int | None = None) -> tuple[T | None, str]:
    """Run one AI evaluation with `retries` retries (default scoring.judge_retries; the virality checks pass
    virality.judge_retries). An answer counts only when `problems(answer)` is empty; errors, timeouts, invalid JSON and
    incomplete answers are retried, then returned as a failure reason. The one retry policy for every evaluation."""
    tries = 1 + max(0, int(scoring(cfg)["judge_retries"] if retries is None else retries))
    last = ""
    for _ in range(tries):
        try:
            result = call()
        except (LLMError, ValidationError) as e:
            last = f"{type(e).__name__}: {e}"
            continue
        bad = problems(result) if problems else []
        if not bad:
            return result, ""
        last = "incomplete answer: " + "; ".join(bad)
    return None, f"{name} failed after {tries} tries ({last[:300]})"


# ---------------------------------------------------------------- the judge

def numbered(script: Script) -> str:
    rows, i = [], 0
    for sec in script.sections:
        for l in sec.lines:
            rows.append(f"{i} [{sec.heading}] {l.narration} | visual: {l.visual}"
                        + (f" | on screen: {l.on_screen_text}" if l.on_screen_text else ""))
            i += 1
    return "\n".join(rows)


def judge_once(cfg: Config, llm: LLM, script: Script) -> ScoreCard:
    """One independent judge run. Every run gets the same instructions, so runs can be compared."""
    rubric = "\n".join(f"- {k}: {v['guide']}" for k, v in llm_criteria(cfg).items())
    system = ("You are a strict YouTube retention editor. You did not write this script. Score each criterion 0-10: "
              "0-2 very poor, 3-4 weak, 5-6 average, 7 publishable, 8 strong, 9 excellent (rare), 10 exceptional. Score "
              "the script, not the topic: a popular subject earns nothing by itself and a new subject loses nothing. For "
              "each criterion quote the weakest line verbatim, give one specific fix (what to write instead, not 'make "
              "it better'), and in `reason` give the evidence in one sentence naming line numbers. Don't give 9 or more "
              "without saying what earns it. Dramatic wording earns nothing unless it improves the story; an accurate "
              "script loses nothing because its subject has no twist. Judge against the channel's style guide, not "
              "your own taste: a different way you would have written it is not a weakness."
              + (f"\n\n{guide}" if (guide := niche.style_guide()) else ""))
    prompt = (f"Channel: {cfg.niche['channel_name']}. {niche.positioning_text(cfg.niche)}\nChannel audience: "
              f"{niche.audience_text(cfg.niche)}\n\nCriteria (score every one, use these exact names):\n"
              f"{rubric}\n\nTitle: {script.title}\nThumbnail text: {script.thumbnail_text}\n\nScript (line number, "
              f"[section], narration | visual note | on-screen text):\n{numbered(script)}")
    return llm.parse(system=system, prompt=prompt, schema=ScoreCard, effort=_effort(cfg), fake=lambda: _fake_card(cfg, script))


def card_problems(cfg: Config, card: ScoreCard) -> list[str]:
    """Why a judge run can't be used: criteria missing, duplicated or scored outside 0-10."""
    names = [s.criterion for s in card.scores]
    out = [f"{c} not scored" for c in llm_criteria(cfg) if c not in names]
    out += [f"{s.criterion} scored {s.score}, outside 0-10" for s in card.scores
            if s.criterion in llm_criteria(cfg) and not 0 <= s.score <= 10]
    out += [f"{c} scored twice" for c in set(names) if names.count(c) > 1 and c in llm_criteria(cfg)]
    return out


def _same(a: str, b: str) -> bool:
    a, b = a.strip().lower(), b.strip().lower()
    return bool(a and b) and (a in b or b in a or difflib.SequenceMatcher(None, a, b).ratio() > 0.8)


def consolidate(cfg: Config, runs: list[ScoreCard]) -> Judgement:
    """Average the runs per criterion and measure their spread. The fix comes from the run closest to the median, so
    one unusually harsh (or kind) run can't set the agenda alone; a weakest line two runs quote is marked common."""
    gap = scoring(cfg)["disagreement"]
    merged, disputed = [], []
    for name in llm_criteria(cfg):
        found = [s for run in runs for s in run.scores if s.criterion == name]
        if not found:
            continue
        values = [max(0, min(10, s.score)) for s in found]
        mid = median(values)
        rep = min(found, key=lambda s: (abs(s.score - mid), s.score))
        common = sum(_same(rep.weakest_line, s.weakest_line) for s in found) >= 2
        spread = max(values) - min(values)
        if spread >= gap:
            disputed.append(name)
        merged.append(JudgedCriterion(criterion=name, score=round(mean(values), 2), runs=values, spread=spread,
                                      stdev=round(pstdev(values), 2), disputed=spread >= gap, weakest_line=rep.weakest_line,
                                      fix=rep.fix, reason=rep.reason, common_weakness=common))
    ranked = sorted(merged, key=lambda c: c.score)
    parts = [f"{len(runs)} judge run(s)."]
    if ranked:
        parts.append("Weakest: " + ", ".join(f"{c.criterion} {c.score:g}" for c in ranked[:3]) + ".")
    parts.append(f"Disputed (runs {gap}+ apart): {', '.join(disputed)}." if disputed else "The runs agree on every criterion.")
    common = [c.criterion for c in merged if c.common_weakness]
    if common:
        parts.append(f"Same weakest line found by several runs: {', '.join(common)}.")
    notes = list(dict.fromkeys(r.summary.strip() for r in runs if r.summary.strip()))
    if notes:
        parts.append("Judge notes: " + " / ".join(n[:300] for n in notes))
    return Judgement(scores=merged, summary=" ".join(parts), runs=len(runs), disputed=disputed)


def judge(cfg: Config, llm: LLM, script: Script) -> Judgement:
    """scoring.judge_runs independent runs, each retried on failure; one tie-break run when criteria are disputed.
    If any run still fails, or there are no runs, the judgement carries `failure` and can't approve anything."""
    wanted = int(scoring(cfg)["judge_runs"] or 0)
    if wanted < 1:
        return Judgement(scores=[], summary="", runs=0, disputed=[], failure="scoring.judge_runs is 0: the script was not judged.")
    runs, errors = [], []
    for _ in range(wanted):
        card, err = attempt(cfg, "Judge", lambda: judge_once(cfg, llm, script), lambda c: card_problems(cfg, c))
        (runs.append(card) if card else errors.append(err))
    result = consolidate(cfg, runs) if runs else Judgement(scores=[], summary="", runs=0, disputed=[])
    if runs and result.disputed and scoring(cfg)["tiebreak"] and not errors:
        card, err = attempt(cfg, "Tie-break judge", lambda: judge_once(cfg, llm, script), lambda c: card_problems(cfg, c))
        if card:
            runs.append(card)
            result = consolidate(cfg, runs)
        else:
            errors.append(err)
    if errors:
        result.failure = f"{len(errors)} of {wanted} judge run(s) failed: {errors[0]}"
    return result


def total(cfg: Config, card: ScoreCard | Judgement) -> float:
    """Script quality 0-100: each criterion's 0-10 score times its weight. Missing criteria add nothing (and the
    judgement is then a failure); scores outside 0-10 are clamped."""
    criteria = llm_criteria(cfg)
    points = sum(criteria[s.criterion]["weight"] * max(0.0, min(10.0, float(s.score))) / 10
                 for s in card.scores if s.criterion in criteria)
    return round(max(0.0, min(100.0, points)), 1)


# ---------------------------------------------------------------- topic potential (never part of approval)

def topic_potential(cfg: Config, video: dict, today: date | None = None) -> dict:
    """0-100 from research data only, never from the script. Each part is 0-10, or None when there is no data for
    it; the score averages the known parts and says how many were known."""
    idea = video.get("idea") or {}
    signals = [s for s in idea.get("signals", []) if isinstance(s, dict) and "views" in s]
    ratio = video.get("outlier_ratio")
    today = today or date.today()
    parts: dict[str, float | None] = {
        # how far competitors' videos on it beat their own channel size (5x or more = 10)
        "competitor_performance": None if ratio is None else round(10 * min(1.0, max(0.0, float(ratio)) / 5), 1),
        # median views of those videos on a log scale (1k = 0, 10M = 10)
        "audience_demand": round(max(0.0, min(10.0, (math.log10(max(1, median(s["views"] for s in signals))) - 3) / 4 * 10)), 1)
        if signals else None,
        # how many different channels did well with it (5+ = 10)
        "popularity": min(10.0, 2.0 * len({s.get("channel") for s in signals})) if signals else None,
        "trend_momentum": None, "search_interest": None, "competition": None, "audience_relevance": None,
    }
    ages = []
    for s in signals:
        try:
            ages.append((today - datetime.strptime(str(s.get("published", ""))[:10], "%Y-%m-%d").date()).days)
        except ValueError:
            pass
    if ages:   # share of the research videos published in the last 30 days
        parts["trend_momentum"] = round(10 * sum(a <= 30 for a in ages) / len(ages), 1)
    known = {k: v for k, v in parts.items() if v is not None}
    return {"score": round(10 * mean(known.values()), 1) if known else None, "known": f"{len(known)} of {len(parts)}",
            "parts": parts, "note": "From research data, not the script; unknown parts have no data source yet."}


# ---------------------------------------------------------------- facts

def evidence_for(video: dict, brief: Brief | None, d: Path | None = None) -> str:
    """What the script's facts may rest on: the brief's claims, any research saved with the idea, and the video's web
    research (media/<id>/research.json, with which quotes were found on their pages)."""
    parts = [f"[{c.id}] ({c.status}) {c.text} | source: {c.source}" + (f" | note: {c.note}" if c.note else "")
             for c in brief.claims] if brief else []
    for sig in (video.get("idea") or {}).get("signals", []):
        if isinstance(sig, dict) and sig.get("research_dossier"):
            parts.append(sig["research_dossier"])
    if d is not None:
        from . import research
        if web := research.load_text(d):
            parts.append(web)
    return "\n".join(parts)


def verify_claims(cfg: Config, llm: LLM, script: Script, evidence: str) -> ClaimVerification:
    prompt = ("List every factual statement in the narration, the on-screen text, the title and the thumbnail text, and "
              "map each to the evidence below. For each give: where it is, the claim, the source URL or name and its "
              "publication date as the evidence gives them (\"unknown\" if not given), the evidence excerpt that bears on "
              f"it, a status ({', '.join(CLAIM_STATUSES)}), confidence (high, medium, low), whether it is critical (a "
              "statistic, a record, a headline fact or something the story depends on), the problem if any (unsupported "
              "statistic, exaggerated, outdated, wrong source, contradicted) and a fix that stays within the evidence. "
              "VERIFIED needs an excerpt that says the same thing; stronger wording than the evidence is at most "
              "PARTIALLY_VERIFIED; a claim the evidence doesn't cover is UNSUPPORTED, never VERIFIED. Evidence marked "
              "needs_human means NEEDS_HUMAN_REVIEW. Also give the claim's evidence_level (one of: "
              + ", ".join(niche.EVIDENCE_LEVELS) + ") and wording_ok: false when the line sounds more certain than that "
              "level allows (a preliminary finding or a single study stated as established fact, speculation stated as "
              "what will happen, a preprint not called one). Skip opinions, questions and the channel outro.\n\n"
              + niche.evidence_text(cfg.niche) + "\n\nEvidence:\n"
              + evidence + f"\n\nTitle: {script.title}\nThumbnail text: {script.thumbnail_text}\n\nScript lines:\n"
              + numbered(script))
    return llm.parse(system="You are a fact checker. You did not write this script.", prompt=prompt,
                     schema=ClaimVerification, effort=_effort(cfg), fake=lambda: _fake_claims(script))


def tidy_claims(claims: list[VerifiedClaim]) -> list[VerifiedClaim]:
    """Never let a claim pass without evidence: an unknown status, or VERIFIED/PARTIALLY_VERIFIED with no source and
    no excerpt, becomes UNSUPPORTED or NEEDS_HUMAN_REVIEW."""
    out = []
    for c in claims:
        status = c.status.strip().upper().replace(" ", "_")
        if status not in CLAIM_STATUSES:
            status = "NEEDS_HUMAN_REVIEW"
        if status in ("VERIFIED", "PARTIALLY_VERIFIED") and not (c.source_url.strip() and c.excerpt.strip()):
            status, c = "UNSUPPORTED", c.model_copy(update={"problem": c.problem or "no evidence quoted"})
        out.append(c.model_copy(update={"status": status}))
    return out


def _at(c: VerifiedClaim) -> str:
    """Where a claim is, with its line number so a rewrite can find its section."""
    return f"Line {c.line} ({c.where})" if c.line >= 0 else c.where


def fact_blocks(claims: list[VerifiedClaim], n: dict | None = None) -> list[str]:
    """Claims that stop approval: anything contradicted; critical claims that are unsupported, need a human, or are
    worded more certainly than their evidence allows; and, on sensitive topics (niche sensitive_review, e.g. health),
    any critical claim short of VERIFIED, which needs your review."""
    out = [f"{_at(c)} is {c.status}: {c.claim} Fix: {c.fix or 'remove it or back it with a source'}" for c in claims
           if c.status == "CONTRADICTED" or (c.critical and c.status in ("UNSUPPORTED", "NEEDS_HUMAN_REVIEW"))]
    out += [f"{_at(c)} states {c.evidence_level.replace('_', ' ') or 'weaker evidence'} as certain: {c.claim} "
            f"Fix: {c.fix or 'word it for its evidence level'}" for c in claims
            if c.critical and not c.wording_ok and c.status != "CONTRADICTED"]
    if n:
        out += [f"{_at(c)} is a sensitive claim ({c.status}) and needs your review: {c.claim}" for c in claims
                if c.critical and c.status == "PARTIALLY_VERIFIED" and niche.sensitive(n, c.claim)]
    return out


def fact_fixes(claims: list[VerifiedClaim]) -> list[str]:
    """Claims worth fixing that don't block: non-critical unsupported ones and partial ones with a named problem."""
    return [f"{_at(c)} is {c.status} ({c.problem or ('worded too certainly' if not c.wording_ok else 'weaker evidence')}): "
            f"{c.claim} Fix: {c.fix}" for c in claims
            if c.fix and c.status != "CONTRADICTED" and not (c.critical and c.status in ("UNSUPPORTED", "NEEDS_HUMAN_REVIEW"))
            and not (c.critical and not c.wording_ok)
            and (c.status in ("UNSUPPORTED", "NEEDS_HUMAN_REVIEW") or (c.status == "PARTIALLY_VERIFIED" and c.problem)
                 or not c.wording_ok)]


# ---------------------------------------------------------------- curiosity and retention (semantic)

def curiosity_audit(cfg: Config, llm: LLM, script: Script) -> RetentionAudit:
    """The six questions, every open loop, flat stretches, and each 15-30 s segment scored on ten retention
    signals. A question mark or a number is not taken as engagement by itself."""
    segs = segments(cfg, script)
    lines = script.lines()
    blocks = []
    for k, (a, b, t0, t1) in enumerate(segs):
        body = "\n".join(f"  {i}: {lines[i].narration}" + (f" [on screen: {lines[i].on_screen_text}]" if lines[i].on_screen_text else "")
                         + f" [visual: {lines[i].visual}]" for i in range(a, b + 1))
        blocks.append(f"Segment {k}: lines {a}-{b}, {_mmss(t0)}-{_mmss(t1)} (estimated)\n{body}")
    prompt = ("Audit this script as a strict retention editor who wants the viewer to think \"I need the next 30 seconds "
              "to find out what happens\". Judge meaning, not punctuation: a question mark or a number is not engaging by "
              "itself.\n1. Answer each question with ok true or false and, if false, a specific fix naming lines:\n"
              + "\n".join(f"- {q}" for q in CURIOSITY_QUESTIONS)
              + "\n2. unpaid_loops: every question or promise the script raises and never answers. flat_stretches: every "
                "stretch over 30 seconds with nothing new (time range, lines, what to add).\n3. segments: one entry per "
                "segment below, in order, with its start_line and end_line copied. Score 0-10: curiosity, new_information, "
                "surprise, emotion, pattern_interrupt, progression, density (10 = every sentence earns its place), visual. "
                "List questions still open at its end, its payoff, the risk viewers leave here (low, medium, high), its "
                "problems (weak opening, boring explanation, repetition, unnecessary narration, no development, unanswered "
                "question) and a concrete rewrite naming lines. Don't invent problems: a clean segment has none.\n\n"
              + "\n\n".join(blocks))
    return llm.parse(system="You did not write this script.", prompt=prompt, schema=RetentionAudit, effort=_effort(cfg),
                     fake=lambda: _fake_audit(segs))


def audit_problems(cfg: Config, script: Script, audit: RetentionAudit) -> list[str]:
    """Why an audit answer can't be used: questions or segments missing, or segments not matching the ones asked."""
    out = [] if len(audit.checks) >= len(CURIOSITY_QUESTIONS) else [f"{len(audit.checks)} of {len(CURIOSITY_QUESTIONS)} questions answered"]
    segs = getattr(audit, "segments", None)
    if segs is not None:
        want = [(a, b) for a, b, _, _ in segments(cfg, script)]
        got = [(s.start_line, s.end_line) for s in segs]
        if got != want:
            out.append(f"segments {got[:4]} don't match the {len(want)} asked")
    return out


def curiosity_fixes(audit: RetentionAudit) -> list[str]:
    """What must change for the script to pass the curiosity gate. Empty means it passes."""
    return ([f"{c.question} Fix: {c.fix}" for c in audit.checks if not c.ok]
            + [f"Pay off this open loop, or remove it: {l}" for l in audit.unpaid_loops]
            + [f"Flat stretch, add something new: {f}" for f in audit.flat_stretches])


def retention_report(cfg: Config, script: Script, audit: RetentionAudit | None = None) -> dict:
    """The estimated timeline and, with an audit, each segment's scores, the weakest segments and whether the
    opening holds. An estimate from the text: not YouTube audience retention."""
    segs = segments(cfg, script)
    rows = []
    reviewed = list(getattr(audit, "segments", None) or [])
    for k, (a, b, t0, t1) in enumerate(segs):
        s = reviewed[k] if k < len(reviewed) else None
        rows.append({"lines": f"{a}-{b}", "start": _mmss(t0), "end": _mmss(t1),
                     "score": round(mean(getattr(s, x) for x in SEGMENT_SIGNALS), 1) if s else None,
                     "risk": s.risk if s else "unknown", "problems": s.problems if s else [], "fix": s.fix if s else "",
                     "unresolved": s.unresolved if s else [], "payoff": s.payoff if s else ""})
    scored = [r for r in rows if r["score"] is not None]
    first = reviewed[0] if reviewed else None
    return {"minutes": round(duration(cfg, script) / 60, 1), "estimated": True, "segments": rows,
            "weakest": sorted(scored, key=lambda r: r["score"])[:3],
            "opening_ok": first is None or (first.risk != "high" and first.curiosity >= 6),
            "first_10s": [l.narration for l, t in zip(script.lines(), timeline(cfg, script)) if t < 10]}


def retention_fixes(report: dict) -> list[str]:
    return [f"Lines {r['lines']} ({r['start']}-{r['end']}, {r['risk']} risk): {'; '.join(r['problems'])}. Fix: {r['fix']}"
            for r in report["segments"] if r["risk"] in ("medium", "high") and r["fix"]]


# ---------------------------------------------------------------- title and thumbnail

def review_packaging(cfg: Config, llm: LLM, script: Script, concept: str = "") -> PackagingReview:
    prompt = (f"Judge this YouTube title and thumbnail for the audience: {niche.audience_text(cfg.niche)}\n"
              f"Channel rules: {niche.packaging_text(cfg.niche)}\n"
              f"Title scores 0-10 for exactly these dimensions: {', '.join(TITLE_DIMS)}.\n"
              f"Thumbnail scores 0-10 for exactly these: {', '.join(THUMB_DIMS)} (judge the text and the concept; there is "
              "no image yet).\ncomplement: do they carry one compelling idea between them without repeating the same "
              "words? misleading: does either promise something the script doesn't deliver? Suggest a better title or "
              "thumbnail text only if it is clearly better and accurate; otherwise leave them empty.\n\n"
              f"Title: {script.title}\nThumbnail text: {script.thumbnail_text}\nThumbnail concept: {concept or 'not given'}\n\n"
              f"What the script delivers (opening and ending):\n"
              + "\n".join(l.narration for l in script.lines()[:6]) + "\n...\n" + "\n".join(l.narration for l in script.lines()[-4:]))
    return llm.parse(system="You are a YouTube packaging editor. You did not write this.", prompt=prompt,
                     schema=PackagingReview, effort=_effort(cfg), fake=_fake_packaging)


def packaging_problems(review: PackagingReview) -> list[str]:
    out = []
    for label, dims, got in (("title", TITLE_DIMS, review.title), ("thumbnail", THUMB_DIMS, review.thumbnail)):
        names = {s.dimension for s in got}
        out += [f"{label} {d} not scored" for d in dims if d not in names]
        out += [f"{label} {s.dimension} scored {s.score}" for s in got if not 0 <= s.score <= 10]
    return out


def packaging_scores(review: PackagingReview) -> tuple[float, float]:
    def avg(rows: list[PackagingScore], dims: tuple) -> float:
        vals = [s.score for s in rows if s.dimension in dims]
        return round(mean(vals), 1) if vals else 0.0
    return avg(review.title, TITLE_DIMS), avg(review.thumbnail, THUMB_DIMS)


def packaging_fixes(cfg: Config, review: PackagingReview) -> list[str]:
    t, th = packaging_scores(review)
    floor = scoring(cfg)["packaging_min"]
    out = []
    if t < floor or any(s.dimension == "accuracy" and s.score < floor for s in review.title):
        out.append(f"Title scores {t}/10" + (f"; try: {review.better_title}" if review.better_title else ""))
    if th < floor:
        out.append(f"Thumbnail text scores {th}/10" + (f"; try: {review.better_thumbnail_text}" if review.better_thumbnail_text else ""))
    if not review.complement:
        out.append(f"Title and thumbnail don't work together: {review.complement_note}")
    return out


# ---------------------------------------------------------------- one assessment, one approval rule

def _locate(script: Script, quote: str) -> int | None:
    """The line a judge quoted, so a fix can name it and the rewrite can stay inside its section."""
    q = (quote or "").strip().lower()
    if not q:
        return None
    best, at = 0.0, None
    for i, l in enumerate(script.lines()):
        n = l.narration.lower()
        r = 1.0 if q in n else difflib.SequenceMatcher(None, q, n).ratio()
        if r > best:
            best, at = r, i
    return at if best >= 0.6 else None


def minimums(cfg: Config) -> dict[str, float]:
    """The criteria that must each reach a score of their own, whatever the total (scoring.criterion_minimums)."""
    known = llm_criteria(cfg)
    return {k: float(v) for k, v in (scoring(cfg).get("criterion_minimums") or {}).items() if k in known}


def under_minimum(cfg: Config, judgement: Judgement) -> list[str]:
    lows = minimums(cfg)
    return [f"{c.criterion} is {c.score:g}/10, under its minimum of {lows[c.criterion]:g}."
            for c in judgement.scores if c.criterion in lows and c.score < lows[c.criterion]]


def _criterion_fixes(cfg: Config, script: Script, judgement: Judgement) -> dict[str, str]:
    """A fix only for a criterion that is not yet publishable: under scoring.improve_below, or under its own minimum.
    A 7 or an 8 is accepted as it is; rewriting it costs calls and risks what already works."""
    below, lows = scoring(cfg)["improve_below"], minimums(cfg)
    out = {}
    for c in judgement.scores:
        if c.score < max(below, lows.get(c.criterion, 0)) and c.fix:
            at = _locate(script, c.weakest_line)
            where = f"Line {at}" if at is not None else "Weakest line"
            out[c.criterion] = (f"{c.criterion} ({c.score:g}/10{', disputed' if c.disputed else ''}): {where} "
                                f"\"{c.weakest_line}\". Fix: {c.fix}")
    return out


def assess(cfg: Config, llm: LLM, script: Script, video: dict, evidence: str, cache: dict | None = None,
           levels: list[str] = (), judged: Judgement | None = None) -> dict:
    """Every check on one version of the script. `blocking` lists what stops approval apart from the score;
    `failures` lists AI evaluations that could not be completed; `fixes` is the ordered work for the next rewrite.
    `judged`: the judgement this exact script already has (earlier_judgement), used instead of judging it again."""
    cache = {} if cache is None else cache
    found = check_structure(cfg, script)
    structure = blocking_structure(cfg, script)
    failures: list[str] = []
    if not script.lines():
        failures.append("Nothing to evaluate: the script has no lines.")
        judgement = Judgement(scores=[], summary="", runs=0, disputed=[], failure=failures[0])
        claims, audit, packaging = [], None, None
    else:
        judgement = judged if judged is not None else judge(cfg, llm, script)
        if judgement.failure:
            failures.append(judgement.failure)
        claims = []
        if not evidence.strip():
            failures.append("No research evidence (brief or dossier) to check the facts against: a human must verify them.")
        else:
            got, err = attempt(cfg, "Fact check", lambda: verify_claims(cfg, llm, script, evidence))
            if got is None:
                failures.append(err)
            else:
                claims = tidy_claims(got.claims)
        audit, err = attempt(cfg, "Curiosity and retention audit", lambda: curiosity_audit(cfg, llm, script),
                             lambda a: audit_problems(cfg, script, a))
        if audit is None:
            failures.append(err)
        key = (script.title, script.thumbnail_text)
        if key not in cache:
            concept = ((video.get("idea") or {}).get("thumbnail_concept") or "")
            cache[key] = attempt(cfg, "Title and thumbnail review", lambda: review_packaging(cfg, llm, script, concept),
                                 packaging_problems)
        packaging, err = cache[key]
        if packaging is None:
            failures.append(err)
    retention = retention_report(cfg, script, audit)
    curiosity_blocks = curiosity_fixes(audit) if audit else []
    uncertainty = niche.uncertainty_problems(list(levels) + [c.evidence_level for c in claims], script.narration())
    blocking = (structure + fact_blocks(claims, cfg.niche) + uncertainty + curiosity_blocks
                + ([] if retention["opening_ok"] else ["The first segment is weak (high risk or little curiosity): sharpen the opening."])
                + ([f"Title or thumbnail is misleading: {packaging.misleading_note}"] if packaging and packaging.misleading else []))

    by_criterion = _criterion_fixes(cfg, script, judgement)
    fixes = [m for _, _, m in found]                                          # 1. structure (mandatory first)
    fixes += fact_blocks(claims, cfg.niche) + uncertainty + fact_fixes(claims)   # 2. facts and their certainty
    for name in PRIORITY:                                                     # 3-9. creative, in priority order
        if name in by_criterion:
            fixes.append(by_criterion.pop(name))
        if name == "curiosity_retention":
            fixes += curiosity_blocks + retention_fixes(retention)
    fixes += list(by_criterion.values())                                      # criteria not in PRIORITY
    return {"script": script, "score": total(cfg, judgement), "card": judgement, "found": found,
            "issues": [m for _, _, m in found], "structure": structure, "claims": claims, "audit": audit,
            "packaging": packaging, "retention": retention, "failures": failures, "blocking": blocking,
            "fixes": list(dict.fromkeys(fixes)), "topic": topic_potential(cfg, video)}


def approval(cfg: Config, state: dict) -> list[str]:
    """The single approval condition: every reason this version can't be SCRIPT_READY. Empty means ready."""
    out = [f"Evaluation failed: {f}" for f in state["failures"]] + list(state["blocking"])
    threshold = scoring(cfg)["script_threshold"]
    if state["score"] < threshold:
        out.append(f"Script quality {state['score']} is under the threshold {threshold}.")
    return out + under_minimum(cfg, state["card"])


def _issue_id(text: str) -> str:
    """Stable across rounds: line numbers and scores change between versions, the issue doesn't."""
    return hashlib.sha1(re.sub(r"[\d.]+", "#", text.split(". Fix:")[0].lower())[:160].encode()).hexdigest()[:10]


def revision_plan(cfg: Config, state: dict) -> list[dict]:
    """One consolidated plan for the next rewrite: every open issue once, blocking ones first, each with where it is,
    which criterion it concerns, the evidence and the fix. This whole plan goes to the writer in a single request."""
    script, blocking = state["script"], set(state["blocking"]) | set(state["structure"])
    section_of = [sec.heading for sec in script.sections for _ in sec.lines]
    plan = []
    for text in state["fixes"]:
        m = re.search(r"\blines? (\d+)", text, re.I)
        line = int(m[1]) if m and int(m[1]) < len(section_of) else None
        criterion = next((c for c in llm_criteria(cfg) if text.startswith(c)), "")
        problem, _, fix = text.partition(" Fix: ")
        plan.append({"id": _issue_id(text), "section": section_of[line] if line is not None else "", "line": line,
                     "criterion": criterion or "mandatory check", "blocking": text in blocking or not criterion,
                     "severity": "blocking" if (text in blocking or not criterion) else "quality",
                     "problem": problem, "fix": fix or problem, "text": text})
    return sorted(plan, key=lambda i: not i["blocking"])


def ledger(previous: list[dict], current: list[dict], ever: set[str]) -> dict:
    """Issues by what happened to them since the last version: resolved, unresolved, new, or reopened (resolved
    earlier and back again, which usually means the judges are wavering, not that the script got worse)."""
    before, now = {i["id"] for i in previous}, {i["id"] for i in current}
    return {"resolved": sorted(before - now), "unresolved": sorted(before & now),
            "new": sorted(now - before - ever), "reopened": sorted((now - before) & ever)}


def _mandatory(state: dict) -> set[str]:
    return {m for k, _, m in state["found"] if k == "mandatory"}


def _length_ok(state: dict) -> bool:
    return not any(rule == "length" for _, rule, _ in state["found"])


def compare(cfg: Config, new: dict, old: dict) -> tuple[bool, str]:
    """Keep a rewrite only if it is safe and better. Returns (keep, the reason, for the review). A rewrite that scores
    lower than the version it would replace is never kept, even one that fixes a blocking problem: the kept version's
    score can only stay or rise (until 2026-11-27 a fix could be kept 2 points lower, so scores fell between rounds)."""
    s = scoring(cfg)
    if new["failures"]:
        return False, f"its evaluation failed ({new['failures'][0][:120]})"
    broken = _mandatory(new) - _mandatory(old)
    if broken:
        return False, f"it breaks a mandatory rule: {sorted(broken)[0]}"
    if len(fact_blocks(new["claims"])) > len(fact_blocks(old["claims"])):
        return False, "it adds a critical factual problem"
    if _length_ok(old) and not _length_ok(new):
        return False, "it moves the length out of the target range"
    old_c = {c.criterion: c.score for c in old["card"].scores}
    drops = [f"{c.criterion} {old_c[c.criterion]:g}->{c.score:g}" for c in new["card"].scores
             if c.criterion in old_c and c.score <= old_c[c.criterion] - s["regression"]]
    note = f"; regressions: {', '.join(drops)}" if drops else ""
    lows = minimums(cfg)
    fell = [f"{c.criterion} {old_c[c.criterion]:g}->{c.score:g}" for c in new["card"].scores
            if c.criterion in lows and c.criterion in old_c and old_c[c.criterion] >= lows[c.criterion] > c.score]
    if fell:
        return False, f"it pushes a critical criterion under its minimum: {', '.join(fell)}"
    gain = round(new["score"] - old["score"], 1)
    fewer = len(new["blocking"]) < len(old["blocking"])
    if len(new["blocking"]) > len(old["blocking"]):
        return False, f"it adds blocking problems ({len(old['blocking'])} -> {len(new['blocking'])}){note}"
    if fewer and gain >= 0:
        return True, f"it fixes {len(old['blocking']) - len(new['blocking'])} blocking problem(s), score {gain:+g}{note}"
    if fewer:
        return False, (f"it fixes {len(old['blocking']) - len(new['blocking'])} blocking problem(s) but scores lower "
                       f"({old['score']:g} -> {new['score']:g}), so the higher-scoring version is kept{note}")
    if gain >= s["min_gain"]:
        return True, f"score {gain:+g}{note}"
    return False, f"score {gain:+g} is under the minimum gain of {s['min_gain']}{note}"


def _fingerprint(script: Script) -> str:
    return hashlib.sha1(script.model_dump_json().encode()).hexdigest()


def _summary(state: dict) -> dict:
    return {"score": state["score"], "blocking": len(state["blocking"]) + len(state["failures"]),
            "words": _words(state["script"].narration()), "minutes": state["retention"]["minutes"],
            "lines": len(state["script"].lines())}


def earlier_openings(db: DB, video_id: int, n: int = 6) -> list[str]:
    """The first lines of the channel's most recent other scripts, so a new one doesn't echo them."""
    out = []
    for v in reversed(db.all()):
        if v["id"] == video_id or not v.get("script"):
            continue
        first = next((l.get("narration", "") for s in v["script"].get("sections", []) for l in s.get("lines", [])), "")
        if first.strip():
            out.append(first.strip()[:200])
        if len(out) >= n:
            break
    return out


def write_and_improve(cfg: Config, db: DB, llm: LLM, video: dict, start: Script | None = None,
                      patience: int | None = None, attempts: int | None = None, force: bool = False) -> float:
    """The bounded script improvement loop.

    GENERATED -> EVALUATED -> (REVISION_REQUIRED -> REWRITTEN -> REEVALUATED)* -> APPROVED | NEEDS_HUMAN_REVIEW

    One round = one consolidated revision plan (every open issue, blocking first) sent to the writer in one request,
    then one evaluation of the whole result. A rewrite is kept only if `compare` accepts it, so the best valid
    version always survives. The loop stops when the script is approved, an evaluation fails, nothing is left to fix,
    rewrites stop helping (scoring.patience), scoring.max_attempts rounds were used in this run, or the video has used
    scoring.max_total_rewrites rewrites across all runs. A script that passes is never rewritten. With `start`,
    improves that draft instead of writing a new one (python -m ytauto improve <id>); `force` lifts only the
    across-runs limit. Writes script_review.md. Returns the final quality score. Never renders."""
    s, d = dict(scoring(cfg)), cfg.video_dir(video["id"])
    if patience is not None:
        s["patience"] = patience
    if attempts is not None:
        s["max_attempts"] = attempts
    used_before = db.rewrite_count(video["id"], REWRITE_LABELS)
    budget = s["max_attempts"] if force else max(0, min(s["max_attempts"], s["max_total_rewrites"] - used_before))
    plan = brief_stage.load(d)
    evidence = evidence_for(video, plan, d)
    cache: dict = {}
    levels = [c.evidence_level for c in plan.claims] if plan else []
    draft = script_stage.lock_title(video, start) if start is not None else \
        script_stage.write(cfg, llm, video, plan, analytics.lessons_for_writer(cfg, db), research.load_text(d),
                           earlier_openings(db, video["id"]))
    log.event(d, "script_state", state=GENERATED, continued=start is not None)

    def measure(candidate: Script) -> dict:
        """assess(), reusing the judgement this exact script already has (same judge), so an unchanged script keeps
        its score instead of moving with judge noise."""
        earlier = earlier_judgement(cfg, db, video["id"], candidate)
        got = assess(cfg, llm, candidate, video, evidence, cache, levels, judged=earlier)
        return got | {"judge_key": judge_key(cfg), "judged_before": earlier is not None}

    state = measure(draft)
    log.event(d, "script_state", state=EVALUATED, score=state["score"], judged_before=state["judged_before"])
    label = "current draft" if start is not None else "first draft"
    first, seen, history = state, {_fingerprint(state["script"])}, []
    _record(db, video, d, state, label, True, label)
    history.append({"label": label, "kept": True, "why": label, **_summary(state)})

    def step(label: str, candidate: Script) -> bool:
        nonlocal state
        if _fingerprint(candidate) in seen:
            history.append({"label": label, "kept": False, "why": "identical to an earlier version", **_summary(state)})
            return False
        seen.add(_fingerprint(candidate))
        log.event(d, "script_state", state=REWRITTEN, label=label)
        new = measure(candidate)
        keep, why = compare(cfg, new, state)
        log.event(d, "script_state", state=REEVALUATED, label=label, kept=keep, score=new["score"])
        _record(db, video, d, new, label, keep, why)
        history.append({"label": label, "kept": keep, "why": why, **_summary(new)})
        if keep:
            state = new
        return keep

    def revise(todo: list[dict]) -> Script:
        fixes = [("[BLOCKING] " if i["blocking"] else "") + i["text"] for i in todo]
        new = script_stage.revise_sections(cfg, llm, state["script"], fixes)
        p = state["packaging"]
        if p and packaging_fixes(cfg, p):   # adopt the reviewer's title/thumbnail; the next assessment checks them
            update = {k: v for k, v in (("title", p.better_title), ("thumbnail_text", p.better_thumbnail_text)) if v.strip()}
            new = new.model_copy(update=update)
        return script_stage.lock_title(video, new)   # a title you chose survives every rewrite

    rejected, n, stop = 0, 0, ""
    previous: list[dict] = []
    ever: set[str] = set()
    plans: list[dict] = []
    while not stop:
        if state["failures"]:
            stop = "an evaluation failed, so nothing can be approved or safely rewritten"
        elif not approval(cfg, state):
            stop = "approved"
        elif not (todo := revision_plan(cfg, state)):
            stop = "it fails approval but no check produced a fix to apply"
        elif n >= budget:
            stop = (f"the limit of {s['max_attempts']} rewrite round(s) for one run was reached" if n >= s["max_attempts"] or force
                    else f"this video has used all {s['max_total_rewrites']} rewrites allowed across runs "
                         f"({used_before} before this run)")
        else:
            n += 1
            moved = ledger(previous, todo, ever)
            ever |= {i["id"] for i in todo}
            previous = todo
            plans.append({"round": n, "issues": [{k: v for k, v in i.items() if k != "text"} for i in todo], **moved})
            (d / "_review").mkdir(parents=True, exist_ok=True)
            (d / "_review" / f"revision_plan_{used_before + n}.json").write_text(
                json.dumps(plans[-1], indent=1, ensure_ascii=False), encoding="utf-8")
            log.event(d, "script_state", state=REVISION_REQUIRED, round=n, issues=len(todo),
                      blocking=sum(i["blocking"] for i in todo), **{k: len(v) for k, v in moved.items()})
            try:
                candidate = revise(todo)
            except (LLMError, ValidationError) as e:   # the writer failed: keep the best version, hand it to a human
                stop = f"the writer failed on rewrite {n} ({type(e).__name__}: {str(e)[:120]}); the best version so far is kept"
                continue
            if step(f"rewrite {n}", candidate):
                rejected = 0
            else:
                rejected += 1
                if rejected >= max(1, s["patience"]):
                    stop = f"{rejected} rewrite(s) in a row were rejected: more rewriting isn't improving it"
    extra = 0   # the optional passes spend the same budget and run only on a script that already passes
    for k in range(s["polish_rounds"]):
        if n + extra >= budget or state["failures"] or approval(cfg, state) or not (todo := revision_plan(cfg, state)):
            break
        extra += 1
        if not step(f"polish {k + 1}", revise(todo)):
            break
    if s.get("dramatize") and not state["failures"] and n + extra < budget:   # kept only if compare accepts it
        step("dramatize", script_stage.dramatize(cfg, llm, state["script"]))

    reasons = approval(cfg, state)
    best, score = state["script"], state["score"]
    outcome = APPROVED if not reasons else NEEDS_HUMAN_REVIEW
    loop = {"outcome": outcome, "stopped_because": stop, "rewrite_rounds_this_run": n, "max_rounds_per_run": s["max_attempts"],
            "rewrites_before_this_run": used_before, "max_total_rewrites": s["max_total_rewrites"],
            "kept": sum(h["kept"] for h in history[1:]), "rejected": sum(not h["kept"] for h in history[1:]), "plans": plans}
    db.update(video["id"], script=best.model_dump(), script_score=score, title=best.title,
              score_card=state["card"].model_dump() | _card_extras(state, reasons) | {"loop": loop})
    write_review(cfg, video, d, state, first, history, reasons, analytics.lessons_for_writer(cfg, db))
    with open(d / "script_review.md", "a", encoding="utf-8") as f:
        f.write(f"\n## Rewrite loop\n\n- Outcome: **{outcome}**\n- Stopped because: {stop}\n"
                f"- Rewrite rounds this run: {n} of {s['max_attempts']} (kept {loop['kept']}, rejected {loop['rejected']})\n"
                f"- Rewrites across all runs: {used_before + n + extra} of {s['max_total_rewrites']}\n"
                + "".join(f"- Round {p['round']}: {len(p['issues'])} issue(s) in one plan; since the last version "
                          f"{len(p['resolved'])} resolved, {len(p['unresolved'])} unresolved, {len(p['new'])} new, "
                          f"{len(p['reopened'])} reopened\n" for p in plans))
    if state["failures"]:
        db.set_status(video["id"], Status.EVALUATION_FAILED, f"evaluation failed: {state['failures'][0][:160]}")
    elif reasons:
        db.set_status(video["id"], Status.SCRIPT_NEEDS_REVIEW, f"{len(reasons)} problem(s) left after {n} rewrite round(s) "
                      f"({stop[:80]}): {reasons[0][:120]}")
    else:
        db.set_status(video["id"], Status.SCRIPT_READY, f"quality {score}")
    log.event(d, "script_state", state=outcome, stopped_because=stop, rounds=n)
    log.event(d, "script_status", ready=not reasons, reasons=reasons[:10], score=score)
    return score


def _card_extras(state: dict, reasons: list[str]) -> dict:
    return {"structural_issues": state["issues"], "blocking_structure": state["structure"],
            "curiosity": state["audit"].model_dump() if state["audit"] else None,
            "claims": [c.model_dump() for c in state["claims"]], "retention": state["retention"],
            "packaging": state["packaging"].model_dump() if state["packaging"] else None,
            "topic_potential": state["topic"], "failures": state["failures"], "approval": reasons}


def _record(db: DB, video: dict, d: Path, state: dict, label: str, kept: bool, why: str) -> None:
    db.add_script_version(video["id"], state["script"].model_dump(), state["score"],
                          state["card"].model_dump() | {"label": label, "kept": kept, "why": why,
                                                        "fingerprint": _fingerprint(state["script"]),
                                                        "judge_key": state.get("judge_key", ""),
                                                        "judged_before": state.get("judged_before", False)})
    log.event(d, "script_version", label=label, kept=kept, why=why, **_summary(state), failures=state["failures"],
              reasons=state["blocking"][:5], disputed=state["card"].disputed)


def evaluate(cfg: Config, llm: LLM, script: Script, outlier_ratio: float | None = None) -> tuple[float, Judgement, list[str]]:
    """Quick check for a post-render revision: the quality score, the judgement, and everything that blocks it
    (blocking structure and a failed judgement). `outlier_ratio` is accepted for old callers and ignored."""
    card = judge(cfg, llm, script)
    return total(cfg, card), card, blocking_structure(cfg, script) + ([card.failure] if card.failure else [])


# ---------------------------------------------------------------- the review you read at checkpoint 2

def _cell(x) -> str:
    return str(x).replace("|", "/").replace("\n", " ")


def write_review(cfg: Config, video: dict, d: Path, state: dict, first: dict, history: list[dict] | None = None,
                 reasons: list[str] | None = None, measured: str = "") -> Path:
    """media/<id>/script_review.md."""
    script, card, ret, topic = state["script"], state["card"], state["retention"], state["topic"]
    reasons = approval(cfg, state) if reasons is None else reasons
    a, b = _summary(first), _summary(state)
    out = [f"# {script.title}", "",
           "| | |", "|---|---|",
           f"| Status | {'READY for your approval' if not reasons else f'NEEDS YOU: {len(reasons)} problem(s)'} |",
           f"| Script quality | **{state['score']}/100** (AI estimate of the script; threshold {scoring(cfg)['script_threshold']}) |",
           f"| Topic potential | {topic['score'] if topic['score'] is not None else 'unknown'}/100 (research data, {topic['known']} parts known; not counted in quality) |",
           f"| Length | {b['words']} words, about {b['minutes']} min (estimated) |",
           f"| Thumbnail text | {_cell(script.thumbnail_text)} |", ""]
    if reasons:
        out += ["## What stops approval", ""] + [f"- {_cell(r)}" for r in reasons] + [""]
    out += ["## Script quality by criterion", "",
            "| Criterion | Weight | Score | Runs | Agreement | Why | Weakest line | Fix |", "|---|---|---|---|---|---|---|---|"]
    weights = llm_criteria(cfg)
    out += [f"| {c.criterion} | {weights.get(c.criterion, {}).get('weight', '?')} | {c.score:g}/10 | {', '.join(map(str, c.runs))} | "
            f"{'DISPUTED' if c.disputed else 'agree'} (spread {c.spread}) | {_cell(c.reason)} | {_cell(c.weakest_line)} | {_cell(c.fix)} |"
            for c in card.scores]
    out += ["", f"**Judges:** {_cell(card.summary) or 'not judged'}", ""]
    out += ["## Topic potential (from research data, not the script)", "", "| Part | Score |", "|---|---|"]
    out += [f"| {k} | {'unknown' if v is None else f'{v:g}/10'} |" for k, v in topic["parts"].items()]
    out += ["", "## Title and thumbnail", ""]
    p = state["packaging"]
    if p:
        t, th = packaging_scores(p)
        out += [f"- Title {t}/10: " + ", ".join(f"{s.dimension} {s.score}" for s in p.title),
                f"- Thumbnail {th}/10: " + ", ".join(f"{s.dimension} {s.score}" for s in p.thumbnail),
                f"- Work together: {'yes' if p.complement else 'no'}. {_cell(p.complement_note)}",
                f"- Misleading: {'YES. ' + _cell(p.misleading_note) if p.misleading else 'no'}"]
        out += [f"- Suggested title: {p.better_title}"] * bool(p.better_title)
        out += [f"- Suggested thumbnail text: {p.better_thumbnail_text}"] * bool(p.better_thumbnail_text)
    else:
        out.append("- Not reviewed.")
    out += ["", "## Structure checks (code)", ""]
    found = state["found"]
    out += [f"- {'MANDATORY' if k == 'mandatory' else ('blocking' if m in state['structure'] else 'editorial')}: {_cell(m)}"
            for k, _, m in found] or ["- All passed."]
    out += ["", "## Fact check", ""]
    if state["claims"]:
        out += ["| # | Where | Claim | Status | Confidence | Critical | Source | Date | Evidence | Fix |", "|---|---|---|---|---|---|---|---|---|---|"]
        out += [f"| {c.id} | {c.where} | {_cell(c.claim)} | {c.status} | {c.confidence} | {'yes' if c.critical else ''} | "
                f"{_cell(c.source_url)} | {_cell(c.source_date)} | {_cell(c.excerpt[:160])} | {_cell(c.fix)} |" for c in state["claims"]]
    else:
        out.append("- No claims checked." + (" " + state["failures"][0] if state["failures"] else ""))
    out += ["", "## Curiosity audit", ""]
    if state["audit"]:
        out += [f"- {'OK' if c.ok else 'FAIL'} {c.question}" + (f" {_cell(c.fix)}" if c.fix else "") for c in state["audit"].checks]
        out += [f"- Open loop not paid off: {_cell(x)}" for x in state["audit"].unpaid_loops]
        out += [f"- Flat: {_cell(x)}" for x in state["audit"].flat_stretches]
    else:
        out.append("- Not completed.")
    out += ["", "## Retention timeline (AI estimate from the text; not YouTube audience retention)", "",
            "| Lines | Time | Score | Risk | Problems | Fix |", "|---|---|---|---|---|---|"]
    out += [f"| {r['lines']} | {r['start']}-{r['end']} | {r['score'] if r['score'] is not None else '-'} | {r['risk']} | "
            f"{_cell('; '.join(r['problems']))} | {_cell(r['fix'])} |" for r in ret["segments"]]
    out += ["", "**Weakest sections:** " + ("; ".join(f"lines {r['lines']} ({r['start']}, {r['score']})" for r in ret["weakest"]) or "n/a"), ""]
    out += ["## Recommended improvements (in rewrite priority order)", ""] + [f"{i + 1}. {_cell(f)}" for i, f in enumerate(state["fixes"][:15])]
    out += ["" if state["fixes"] else "- None.", "## First draft vs final", "", "| | First draft | Final |", "|---|---|---|"]
    out += [f"| {k} | {a[k]} | {b[k]} |" for k in ("score", "blocking", "words", "minutes", "lines")]
    out += ["", "## Rewrite history", "", "| Version | Kept | Score | Blocking | Why |", "|---|---|---|---|---|"]
    out += [f"| {h['label']} | {'yes' if h['kept'] else 'no'} | {h['score']} | {h['blocking']} | {_cell(h['why'])} |" for h in history or []]
    out += ["", "## Measured results of earlier videos (real YouTube data)", "", measured or "- None yet.", "", "## Script", ""]
    starts = timeline(cfg, script)
    i = 0
    for sec in script.sections:
        out += [f"### {sec.heading}", ""]
        for l in sec.lines:
            tag = " ".join(x for x in ({"slow": "slow", "fast": "fast"}.get(l.pace, ""),
                                       f"pause {l.pause_after}s" if abs(l.pause_after - DEFAULT_PAUSE) > 0.01 else "") if x)
            out.append(f"`{_mmss(starts[i])}` {l.narration}" + (f"  `{tag}`" if tag else "") + "  ")
            if l.on_screen_text:
                out.append(f"  *On screen:* **{l.on_screen_text}**  ")
            out.append("")
            i += 1
    out += ["## Sources", ""] + [f"- {x}" for x in script.sources]
    path = d / "script_review.md"
    d.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return path


# ---------------------------------------------------------------- dry-run fakes (DRY_RUN only; llm.parse never uses them live)

def _fake_card(cfg: Config, script: Script) -> ScoreCard:
    """Dry run: hook and curiosity rise with each '(revised)' so the loop is exercised end to end."""
    revisions = script.narration().count("(revised)")
    first = script.lines()[0].narration if script.lines() else ""
    return ScoreCard(summary="Dry-run score card.", scores=[
        CriterionScore(criterion=name, score=min(10, 5 + 2 * revisions) if name in ("hook", "curiosity_retention") else 8,
                       weakest_line=first, fix="Open on the single most surprising number.", reason="Dry run.")
        for name in llm_criteria(cfg)])


def _fake_claims(script: Script) -> ClaimVerification:
    return ClaimVerification(claims=[VerifiedClaim(
        id=1, where="line 0", line=0, claim=script.lines()[0].narration if script.lines() else "", source_url="dry-run source",
        source_date="unknown", excerpt="Dry-run evidence.", status="VERIFIED", confidence="high", critical=False, problem="", fix="")])


def _fake_audit(segs: list) -> RetentionAudit:
    return RetentionAudit(checks=[CuriosityCheck(question=q, ok=True, fix="") for q in CURIOSITY_QUESTIONS],
                          unpaid_loops=[], flat_stretches=[],
                          segments=[Segment(start_line=a, end_line=b, curiosity=7, new_information=7, surprise=7, emotion=7,
                                            pattern_interrupt=7, progression=7, density=7, visual=7, unresolved=[], payoff="",
                                            risk="low", problems=[], fix="") for a, b, _, _ in segs])


def _fake_packaging() -> PackagingReview:
    return PackagingReview(title=[PackagingScore(dimension=x, score=7, note="") for x in TITLE_DIMS],
                           thumbnail=[PackagingScore(dimension=x, score=7, note="") for x in THUMB_DIMS],
                           complement=True, complement_note="", misleading=False, misleading_note="",
                           better_title="", better_thumbnail_text="")

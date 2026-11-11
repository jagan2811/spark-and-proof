"""Topic-selection score: is this idea worth making for Spark and Proof? One Claude call grades every proposed idea
on niche.yaml `topic_scoring` (curiosity, research credibility, storytelling, novelty, visuals, relevance, evergreen
value, timeliness), each with a reason and the evidence for it.

This is a decision aid at checkpoint 1, kept apart from the script quality score and the Virality Score. It is not
a prediction of views or revenue: market research (RPM) is never an input. An idea with weak or missing research
is flagged needs_research and never recommended, however curious or popular the topic is.
"""
from __future__ import annotations

import difflib
import re

from ..config import Config
from ..llm import LLM
from ..schemas import IdeaProposal, TopicCriterion, TopicEvaluation, TopicEvaluations


def criteria(cfg: Config) -> dict:
    return cfg.niche["topic_scoring"]["criteria"]


def total(cfg: Config, ev: TopicEvaluation) -> float:
    c = criteria(cfg)
    return round(sum(c[s.criterion]["weight"] * max(0, min(10, s.score)) / 10 for s in ev.scores if s.criterion in c), 1)


def problems(cfg: Config, ev: TopicEvaluation) -> list[str]:
    names = [s.criterion for s in ev.scores]
    return [f"{c} not scored" for c in criteria(cfg) if c not in names] + \
        [f"{s.criterion} scored {s.score}" for s in ev.scores if not 0 <= s.score <= 10]


def verdict(cfg: Config, ev: TopicEvaluation, idea: IdeaProposal, gap: float = 0.0, channels: int | None = None) -> dict:
    """The stored topic score: total, each criterion with reason and evidence, and whether it is recommended. Weak
    or missing research blocks the recommendation; an under-represented pillar earns a small, capped bonus for
    ordering only."""
    t = cfg.niche["topic_scoring"]
    cred = next((s for s in ev.scores if s.criterion == "research_credibility"), None)
    no_research = not idea.signal_video_ids and ev.research_found.strip().lower() in ("", "none", "none found")
    flags = []
    if cred is None or cred.score < t["min_research_credibility"] or cred.evidence.strip().lower() in ("", "none"):
        flags.append("needs_research: no credible research behind it yet")
    if no_research:
        flags.append("needs_research: no research signal or source given")
    if not idea.central_question.strip():
        flags.append("no central question")
    need = t.get("min_signal_channels", 2)
    if channels is not None and channels < need:   # one viral video is luck; several channels is demand
        flags.append(f"thin_demand: only {channels} channel(s) show demand for it (needs {need} independent channels)")
    score = total(cfg, ev)
    bonus = round(min(t["balance_bonus"], max(0.0, gap) / 0.2 * t["balance_bonus"]), 1) if not flags else 0.0   # full bonus at 20 points under
    return {"score": score, "rank_score": round(score + bonus, 1), "balance_bonus": bonus, "recommended": not flags,
            "flags": flags, "research_found": ev.research_found,
            "criteria": [s.model_dump() | {"weight": criteria(cfg).get(s.criterion, {}).get("weight")} for s in ev.scores],
            "note": "Topic-selection score: how promising the topic is for this channel. Not a prediction of views or revenue."}


def evaluate(cfg: Config, llm: LLM, ideas: list[IdeaProposal], signals: list[dict]) -> list[TopicEvaluation | None]:
    """One evaluation per idea, in order; None for an idea the answer left out or scored incompletely."""
    if not ideas:
        return []
    c = criteria(cfg)
    prompt = ("Score each proposed video idea 0-10 on every criterion below, with a one-sentence reason and the evidence "
              "behind the score (signal video ids, named studies, agencies or publications; write \"none\" if nothing "
              "supports it). research_found names the credible research the video could rest on, or \"none found\". "
              "Popularity alone is not credibility: a viral claim with no study behind it scores low on "
              "research_credibility. Never invent a study.\n\nCriteria:\n"
              + "\n".join(f"- {k} (weight {v['weight']}): {v['guide']}" for k, v in c.items())
              + "\n\nIdeas:\n" + "\n".join(f"{i}. [{x.pillar}] {x.working_title}: {x.premise} Question: {x.central_question} "
                                          f"Story: {x.storytelling_opportunity} Signals: {x.signal_video_ids}" for i, x in enumerate(ideas))
              + "\n\nResearch signals:\n" + "\n".join(f"{s['video_id']}: {s.get('title', '')} ({s.get('channel', '')}, "
                                                       f"{s.get('views', 0):,} views)" for s in signals[:40]))
    result = llm.parse(system="You judge science video topics for an evidence-led documentary channel. Evidence first.",
                       prompt=prompt, schema=TopicEvaluations, effort=cfg.settings["llm"]["judge_effort"],
                       fake=lambda: _fake(cfg, ideas))
    by_idea = {e.idea: e for e in result.evaluations}
    return [by_idea[i] if i in by_idea and not problems(cfg, by_idea[i]) else None for i in range(len(ideas))]


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 3}


def duplicate_of(title: str, question: str, existing: list[str]) -> str | None:
    """An existing title this idea repeats: near-identical wording, or mostly the same key words."""
    mine = _words(title) | _words(question)
    for e in existing:
        theirs = _words(e)
        same = difflib.SequenceMatcher(None, title.lower(), e.lower()).ratio() > 0.8
        overlap = len(mine & theirs) / max(1, min(len(mine), len(theirs))) if mine and theirs else 0
        if same or (overlap >= 0.75 and len(mine & theirs) >= 3):
            return e
    return None


def _fake(cfg: Config, ideas: list[IdeaProposal]) -> TopicEvaluations:
    return TopicEvaluations(evaluations=[TopicEvaluation(idea=i, research_found="Dry-run research", scores=[
        TopicCriterion(criterion=k, score=7, reason="Dry run.", evidence=", ".join(x.signal_video_ids) or "none")
        for k in criteria(cfg)]) for i, x in enumerate(ideas)])

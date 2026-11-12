"""Stage 2a: the brief, approved before any script is written. One call lists the claims the video can make (with
sources and how sure they are), weighs three story concepts and at least three hooks, and outlines the chosen story.
Saved as media/<id>/brief.json (read by the writer) and brief.md (for you)."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .. import niche
from ..config import Config
from ..llm import LLM
from ..schemas import Beat, Brief, Claim, Concept, Hook

CONCEPT_SCORES = ("curiosity", "emotion", "originality", "progression", "relevance", "evidence")
HOOK_SCORES = ("curiosity", "clarity", "originality", "relevance")
BEATS = ", ".join(niche.FRAMEWORK)


def make(cfg: Config, llm: LLM, video: dict, lessons: str = "", research: str = "", story: str = "") -> Brief:
    """`research` is the web research (research.py): cite its sources by URL; what it lists as not found stays out.
    `story` is your choice of story concept (rebrief): it becomes the chosen concept, and the hooks and outline are
    planned for it."""
    idea = video.get("idea") or {}
    prompt = (
        "Plan a YouTube video before it is written. Return:\n"
        "- claims: every key fact, discovery, number or quote the video needs, each with its source (publication, title, "
        "URL when known), source_title, author (person or organization), published (date, or \"unknown\"), source_type "
        f"(one of: {', '.join(niche.SOURCE_TYPES)}; arXiv, bioRxiv and medRxiv are preprint), passage (the supporting "
        "words or where in the source they are), evidence_level (one of: " + ", ".join(niche.EVIDENCE_LEVELS) + "), "
        "limitations, and status: supported (the research below backs it), uncertain (sources disagree or are thin), "
        "or needs_human (you could not verify it here). Use only the research given; never invent a source, study, "
        "author, number or quote. Note contradictions and anything that may be out of date.\n"
        "- concepts: exactly 3 different storytelling approaches, each scored 1-10 for "
        + ", ".join(CONCEPT_SCORES) + " (evidence = how well the supported claims carry it), with one line on why. "
        "chosen_concept is the 0-based index of the strongest.\n"
        "- hooks: at least 3 openings for the chosen concept, each one or two sentences: a surprising fact, question, "
        "contradiction or discovery; no greeting; never the whole answer. Score each 1-10 for "
        + ", ".join(HOOK_SCORES) + ". chosen_hook is the 0-based index of the strongest.\n"
        f"- outline: 6-10 beats in order, each with purpose (one of: {BEATS}; use the beats this topic needs, not all of "
        "them), the section heading (first 'The Spark', last 'The Proof'), what happens, the claim ids it uses, the open "
        "loop it plants and where it pays off. Every open loop must be paid off in a later beat. If any claim is "
        "uncertain or weaker than strong_supporting_evidence, include a limitations beat.\n"
        "- recommendation: two sentences on why this concept and hook.\n\n"
        f"{niche.positioning_text(cfg.niche)}\n{niche.evidence_text(cfg.niche)}\n{niche.storytelling_text(cfg.niche)}\n"
        f"{niche.editorial_text(cfg.niche)}\n\n"
        f"Audience: {niche.audience_text(cfg.niche)}\nPillar: {video['pillar']} - {cfg.niche['pillars'][video['pillar']]['brief']}\n"
        f"Central question: {idea.get('central_question') or video['title']}\nWorking title: {video['title']}\n"
        f"Premise: {video['premise']}\n"
        + (f"\n{research}\n\nCite claims from the web research above by the source's URL. A finding marked NO CONFIRMED "
           "SOURCE, or a quote NOT found on its page, is at most uncertain. Anything under 'Not found' is needs_human.\n"
           if research else "\nNo web research is available for this video: every claim the signals below don't support "
                            "is needs_human.\n")
        + f"\nWhy the idea was chosen (YouTube videos on the subject):\n{json.dumps(idea.get('signals', []), indent=1)}"
        + (f"\n\n{lessons}" if lessons else "")
        + (f"\n\nTHE STORY IS CHOSEN: {story}. Make it concepts[0] and chosen_concept 0, and plan the hooks and the "
           "outline for this story; the other two concepts are alternatives only." if story else ""))
    brief = llm.parse(system="You plan evidence-based science videos. Accuracy comes before suspense.", prompt=prompt,
                      schema=Brief, effort=cfg.settings["llm"]["writer_effort"], fake=lambda: _fake(video))
    brief.chosen_concept = min(max(brief.chosen_concept, 0), len(brief.concepts) - 1)
    brief.chosen_hook = min(max(brief.chosen_hook, 0), len(brief.hooks) - 1)
    return attach_urls(brief, research_text(video) + "\n" + research)


def research_text(video: dict) -> str:
    return "\n".join(s.get("research_dossier", "") for s in (video.get("idea") or {}).get("signals", []) if isinstance(s, dict))


def dossier_sources(text: str) -> dict[str, list[str]]:
    """Publication name -> URLs, from a dossier's source lines ("- Quanta Magazine, ...: https://...")."""
    out: dict[str, list[str]] = {}
    for m in re.finditer(r"^- ([^,:\n]+)[^\n]*?(https?://\S+)", text, re.M):
        out.setdefault(m.group(1).strip(), []).append(m.group(2).rstrip(".,)"))
    return out


def attach_urls(brief: Brief, research: str) -> Brief:
    """A claim that names a publication without its URL gets the URL the research lists for that publication, so
    every citation can be found. Nothing is invented: a name the research doesn't list stays as it is."""
    sources = dossier_sources(research)
    for c in brief.claims:
        if re.search(r"https?://|doi", c.source, re.I):
            continue
        urls = [u for name, us in sources.items() if len(name) >= 4
                and re.search(rf"(?<![a-z0-9]){re.escape(name.lower())}(?![a-z0-9])", c.source.lower()) for u in us]
        if urls:
            c.source = f"{c.source.strip()}: " + " ; ".join(dict.fromkeys(urls))
    return brief


def problems(brief: Brief) -> list[str]:
    """What makes a brief unusable, checked in code."""
    out = []
    if len(brief.concepts) != 3:
        out.append(f"{len(brief.concepts)} concepts instead of 3")
    if len(brief.hooks) < 3:
        out.append(f"only {len(brief.hooks)} hooks")
    if not brief.outline or brief.outline[0].heading != "The Spark" or brief.outline[-1].heading != "The Proof":
        out.append("the outline must open with 'The Spark' and close with 'The Proof'")
    ids = {c.id for c in brief.claims}
    missing = sorted({i for b in brief.outline for i in b.claim_ids} - ids)
    if missing:
        out.append(f"the outline cites claims that don't exist: {missing}")
    bad_level = [c.id for c in brief.claims if c.evidence_level and c.evidence_level not in niche.EVIDENCE_LEVELS]
    if bad_level:
        out.append(f"claims {bad_level} have an unknown evidence level")
    unlevelled = [c.id for c in brief.claims if not c.evidence_level]
    if unlevelled:
        out.append(f"claims {unlevelled[:8]} have no evidence level")
    unsourced = [c.id for c in brief.claims if not c.source.strip()]
    if unsourced:
        out.append(f"claims {unsourced[:8]} have no source")
    out += [f"claim {c.id}: {p}" for c in brief.claims for p in niche.source_problems([c.source]) if c.source.strip()]
    pre = [c.id for c in brief.claims if (c.source_type == "preprint" and not niche.VENUE.search(c.source))
           or niche.is_preprint(c.source)]
    if pre and not any("preprint" in (c.limitations + c.note).lower() or "peer" in (c.limitations + c.note).lower()
                       for c in brief.claims if c.id in pre):
        out.append(f"claims {pre} rest on preprints; say in their limitations that they are not yet peer-reviewed")
    unsure = [c.id for c in brief.claims if c.status == "uncertain" or c.evidence_level in niche.UNCERTAIN_LEVELS]
    if unsure and not any(b.purpose == "limitations" for b in brief.outline):
        out.append(f"claims {unsure[:6]} are uncertain, but the outline has no limitations beat")
    unknown = [b.purpose for b in brief.outline if b.purpose not in niche.FRAMEWORK]
    if unknown:
        out.append(f"outline beats with unknown purposes: {sorted(set(unknown))}")
    return out


def save(d: Path, brief: Brief) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    (d / "brief.json").write_text(brief.model_dump_json(indent=1), encoding="utf-8")
    c, h = brief.concepts[brief.chosen_concept], brief.hooks[brief.chosen_hook]
    out = ["# Brief", "", brief.recommendation, "", "## Claims", "",
           "| # | Claim | Source | Status |", "|---|---|---|---|"]
    out += [f"| {x.id} | {x.text} | {x.source} | {x.status}{': ' + x.note if x.note else ''} |" for x in brief.claims]
    out += ["", "## Story concepts", "", "| | Concept | " + " | ".join(CONCEPT_SCORES) + " | Why |", "|---|---|" + "---|" * (len(CONCEPT_SCORES) + 1)]
    out += [f"| {'**chosen**' if n == brief.chosen_concept else ''} | **{x.name}**: {x.summary} | "
            + " | ".join(str(getattr(x, s)) for s in CONCEPT_SCORES) + f" | {x.why} |" for n, x in enumerate(brief.concepts)]
    out += ["", "## Hooks", "", "| | Hook | " + " | ".join(HOOK_SCORES) + " | Why |", "|---|---|" + "---|" * (len(HOOK_SCORES) + 1)]
    out += [f"| {'**chosen**' if n == brief.chosen_hook else ''} | {x.text} | " + " | ".join(str(getattr(x, s)) for s in HOOK_SCORES)
            + f" | {x.why} |" for n, x in enumerate(brief.hooks)]
    out += ["", f"## Outline: {c.name}", ""]
    out += [f"{n}. **{b.heading}** ({b.purpose}): {b.summary} Claims {b.claim_ids}."
            + (f" Opens: {b.open_loop}" if b.open_loop else "") + (f" Pays off: {b.payoff}" if b.payoff else "")
            for n, b in enumerate(brief.outline, 1)]
    out += ["", f"Chosen hook: \"{h.text}\"", ""]
    path = d / "brief.md"
    path.write_text("\n".join(out), encoding="utf-8")
    return path


def unlinked(brief: Brief) -> list[int]:
    """Claims whose source has no URL or DOI. A brief with any of these is not approved without your explicit say-so:
    they come back later as facts the check can't verify."""
    return [c.id for c in brief.claims if not niche.has_link(c.source)]


def load(d: Path) -> Brief | None:
    f = d / "brief.json"
    return Brief.model_validate_json(f.read_text(encoding="utf-8")) if f.exists() else None


def _fake(video: dict) -> Brief:
    return Brief(
        claims=[Claim(id=1, text="A lab did something new.", source="Dry-run journal article, https://doi.org/10.0000/dry-run",
                      status="supported", note="", evidence_level="strong_supporting_evidence",
                      source_type="peer_reviewed_research", source_title="Dry run", author="Dry-run lab", published="unknown")],
        concepts=[Concept(name=f"Angle {n}", summary="Placeholder", why="Dry run", curiosity=7, emotion=6, originality=6,
                          progression=7, relevance=7, evidence=6) for n in range(3)],
        chosen_concept=0,
        hooks=[Hook(text=f"Hook {n}?", why="Dry run", curiosity=7, clarity=7, originality=6, relevance=7) for n in range(3)],
        chosen_hook=0,
        outline=[Beat(heading=h, purpose=p, summary="Placeholder", claim_ids=[1], open_loop="", payoff="")
                 for h, p in (("The Spark", "spark"), ("What happened", "investigation"), ("The Proof", "proof"))],
        recommendation="Dry run.")

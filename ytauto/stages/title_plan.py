"""Titles, as their own stage: a script that scores well doesn't automatically have a title people click.

One Claude call reads the whole script and finds its strongest reason to click (the central question, the most
surprising discovery, the misconception it challenges, the payoff), then writes 20 genuinely different titles in the
mix set in niche.yaml `packaging.title.mix` (curiosity, mystery, unexpected, how it works, consequence,
counterintuitive), each scored on `packaging.title.scoring` with its weakness, an improved version, the script lines
that back it and a thumbnail idea. Code rejects anything misleading, too long, shouting, dated, banned, off-brand or a
near-copy of a competing video; ranks the rest; picks one title and three A/B title-thumbnail pairs.

Competition comes from real YouTube search results for the plan's search phrases (titles and views of what already
ranks). There is no search-volume data: the search score is the model's judgement and is labelled so. Measured
results of earlier titles (by strategy) go into the prompt as a small, observational sample. Scores rank titles; they
never predict CTR or views and never override accuracy.
"""
from __future__ import annotations

import difflib
import json
import re
from pathlib import Path
from statistics import median

from .. import niche, quota
from ..config import Config, env
from ..llm import LLM
from ..schemas import Script, ThumbScore, TitleAnalysis, TitleCandidate, TitlePlan

ACRONYM = re.compile(r"^[A-Z0-9]{2,4}s?$")   # AI, GPS, NASA, CPUs stay capitalised
YEAR = re.compile(r"\b(19|20)\d{2}\b")


def spec(cfg: Config) -> dict:
    return cfg.niche["packaging"]["title"]


def weighted(cfg: Config, c: TitleCandidate) -> float:
    w = spec(cfg)["scoring"]
    return round(sum(w[s.criterion]["weight"] * max(0, min(10, s.score)) / 10 for s in c.scores if s.criterion in w), 1)


def band(cfg: Config, score: float) -> str:
    return next(label for floor, label in spec(cfg)["bands"] if score >= floor)


def title_problems(cfg: Config, title: str, script_text: str = "", competitors: list[str] = ()) -> list[str]:
    """Why a title can't be used, whatever it scores."""
    s, out = spec(cfg), []
    if len(title) > s["max_chars"]:
        out.append(f"{len(title)} characters (max {s['max_chars']})")
    shouting = [w for w in re.findall(r"[A-Za-z0-9']+", title) if len(w) > 2 and w.isupper() and not ACRONYM.match(w)]
    if len(shouting) >= 2 or (shouting and len(shouting[0]) > 4):
        out.append(f"capitals: {' '.join(shouting)}")
    if title.count("!") > 1 or "?!" in title:
        out.append("too many exclamation marks")
    low = title.lower()
    out += [f"banned phrase \"{p}\"" for p in s.get("banned_phrases", []) if p in low]
    if (m := YEAR.search(title)) and m.group(0) not in script_text:
        out.append(f"a date ({m.group(0)}) the video doesn't rest on")
    out += [f"crosses a red line ({r})" for r in niche.red_lines(title)]
    out += niche.brand_problems(cfg.niche, title)
    for c in competitors:
        if difflib.SequenceMatcher(None, low, c.lower()).ratio() > 0.8:
            out.append(f"too close to an existing video: \"{c}\"")
            break
    return out


def candidate_problems(cfg: Config, c: TitleCandidate, n_lines: int, script_text: str, competitors: list[str]) -> list[str]:
    out = title_problems(cfg, c.title, script_text, competitors)
    if c.misleading:
        out.append(f"misleading: {c.accuracy_note}")
    if not c.supported_by_lines or any(not 0 <= i < n_lines for i in c.supported_by_lines):
        out.append("not tied to script lines that deliver it")
    return out


def plan_problems(cfg: Config, plan: TitlePlan) -> list[str]:
    """Why an answer can't be used: too few titles, the wrong mix, near-duplicates, missing scores."""
    mix, out = spec(cfg)["mix"], []
    want = sum(mix.values())
    if len(plan.candidates) < want:
        out.append(f"{len(plan.candidates)} titles, need {want}")
    for strategy, n in mix.items():
        got = sum(c.strategy == strategy for c in plan.candidates)
        if got < n - 1:
            out.append(f"{got} {strategy} titles, need about {n}")
    titles = [c.title.lower() for c in plan.candidates]
    dupes = {a for i, a in enumerate(titles) for b in titles[i + 1:] if difflib.SequenceMatcher(None, a, b).ratio() > 0.85}
    if dupes:
        out.append(f"near-duplicate titles: {sorted(dupes)[0]}")
    names = set(spec(cfg)["scoring"])
    bad = [c.title for c in plan.candidates if {x.criterion for x in c.scores} != names or len(c.scores) != len(names)
           or any(not 0 <= x.score <= 10 for x in c.scores)]
    if bad:
        out.append(f"{len(bad)} title(s) not scored on exactly {sorted(names)}: {bad[0][:40]}")
    if not plan.analysis.primary_keyword.strip():
        out.append("no primary keyword")
    return out


def propose(cfg: Config, llm: LLM, script: Script, measured: str = "", feedback: list[str] = ()) -> TitlePlan:
    s, n = spec(cfg), cfg.niche
    lines = "\n".join(f"{i} [{sec.heading}] {l.narration}" for i, (sec, l) in enumerate(
        (sec, l) for sec in script.sections for l in sec.lines))
    prompt = (
        "Write YouTube titles for this video. Don't describe the video: find the one question, discovery or surprising "
        "idea that would make someone stop scrolling, and make sure the video answers it. The most important fact is "
        "not automatically the most clickable angle.\n"
        "First the analysis: central_topic, audience_question, surprising_discovery, curiosity_angle, misconception "
        "(\"\" if none), payoff, primary_keyword.\n"
        f"Then exactly {sum(s['mix'].values())} candidates in this mix: "
        + ", ".join(f"{v} {k}" for k, v in s["mix"].items())
        + ". Each a distinct angle or trigger, not a variation of another. Each at most "
          f"{s['max_chars']} characters, plain words, the subject clear, keywords only where natural. Never: misleading "
          "claims, unsupported superlatives, fake urgency, excess capitals or exclamation marks, generic titles, keyword "
          "stuffing, unnecessary dates, artificial mystery the video can't resolve, or these phrases: "
          + ", ".join(s.get("banned_phrases", [])) + ". For each: strategy, trigger, scores 0-10 with a reason for "
          "exactly: " + "; ".join(f"{k} ({v['guide']})" for k, v in s["scoring"].items())
        + ". Don't inflate scores: name each title's weakness, even a strong one. Give improved (a better version, or "
          "\"\"), supported_by_lines (script lines that deliver it), misleading and accuracy_note, and a thumbnail_idea "
          "that complements it without repeating it.\n"
          "Finally: secondary_keywords, 3 search_phrases people actually type about this subject, and a natural "
          "opening_sentence for the description.\n"
        f"Channel: {n['channel_name']}, {n['tagline']} Audience: {niche.audience_text(n)}\n"
        f"Packaging rules: {niche.packaging_text(n)}\n"
        + (f"{measured}\n" if measured else "")
        + ("Feedback to address:\n" + "\n".join(f"- {f}" for f in feedback) + "\n" if feedback else "")
        + f"\nScript (line number, [section], narration):\n{lines}")
    return llm.parse(system="You are a YouTube title strategist for an evidence-led science channel. Curiosity the video "
                            "can pay off; never deception.", prompt=prompt, schema=TitlePlan,
                     effort=cfg.settings["llm"]["judge_effort"], fake=lambda: _fake(cfg, script))


def competition(cfg: Config, phrases: list[str]) -> dict:
    """What already ranks for each search phrase on YouTube: top titles and their views. 100 quota units per phrase.
    No search-volume data exists in the API, so none is reported."""
    if cfg.dry_run or not env("YOUTUBE_API_KEY") or not phrases:
        return {"available": False, "note": "not checked (dry run or no YOUTUBE_API_KEY)", "phrases": {}}
    if until := quota.blocked_until():
        return {"available": False, "phrases": {},
                "note": f"not checked: the YouTube API quota is used up until about {until:%H:%M} UTC"}
    from .ideas import _get
    out = {}
    for phrase in phrases[:3]:
        try:
            ids = [i["id"]["videoId"] for i in _get("search", part="id", q=phrase, type="video", order="relevance",
                                                       maxResults=10, relevanceLanguage=cfg.niche["language"]).get("items", [])]
            vids = _get("videos", part="snippet,statistics", id=",".join(ids)).get("items", []) if ids else []
        except Exception as e:   # research is evidence, not a gate: record why it is missing
            out[phrase] = {"error": f"{type(e).__name__}: {e}"[:200]}
            continue
        rows = [{"title": v["snippet"]["title"], "channel": v["snippet"]["channelTitle"],
                 "views": int(v["statistics"].get("viewCount", 0))} for v in vids]
        out[phrase] = {"results": rows, "median_views": int(median([r["views"] for r in rows])) if rows else 0}
    return {"available": True, "note": "Top 10 YouTube results per phrase now. Search volume is not available.", "phrases": out}


def select(cfg: Config, plan: TitlePlan, script: Script, comp: dict) -> dict:
    competitors = [r["title"] for p in comp.get("phrases", {}).values() for r in p.get("results", [])]
    text, n_lines = script.narration(), len(script.lines())
    rows = []
    for i, c in enumerate(plan.candidates):
        problems = candidate_problems(cfg, c, n_lines, text, competitors)
        score = weighted(cfg, c)
        better = c.improved.strip()
        rows.append({"index": i, "score": score, "band": band(cfg, score), "problems": problems,
                     "eligible": not problems and score >= spec(cfg)["min_score"],
                     "improved_ok": bool(better) and not title_problems(cfg, better, text, competitors), **c.model_dump()})
    ranked = sorted((r for r in rows if r["eligible"]), key=lambda r: r["score"], reverse=True)
    ab = []
    for r in ranked:
        if all(r["strategy"] != x["strategy"] for x in ab):
            ab.append(r)
        if len(ab) == 3:
            break
    return {"analysis": plan.analysis.model_dump(), "candidates": rows, "top5": [r["index"] for r in ranked[:5]],
            "recommended": ranked[0]["index"] if ranked else None, "ab": [r["index"] for r in ab],
            "seo": {"primary_keyword": plan.analysis.primary_keyword, "secondary_keywords": plan.secondary_keywords,
                    "search_phrases": plan.search_phrases, "opening_sentence": plan.opening_sentence},
            "competition": comp, "status": "ok" if ranked else "needs_rethink",
            "note": "Title scores rank candidates; they are not CTR or view predictions and never override accuracy."}


def measured_titles(cfg: Config, db) -> str:
    """Real results of earlier titles, by strategy, labelled as a small observational sample."""
    from .analytics import performance_patterns
    rows = [p for p in performance_patterns(cfg, db) if p.get("title_strategy")]
    if not rows:
        return ""
    return ("MEASURED results of earlier titles (small sample; differences in topic, age and traffic source mean this "
            "is not proof of what caused them):\n" + "\n".join(
                f"- \"{p['title']}\" ({p['title_strategy']}): " + (f"CTR {p['ctr']:.1f}%, " if p.get("ctr") is not None else "")
                + f"{p['views']} views, {p['average_percentage_viewed'] or 0:.0f}% watched" for p in rows))


def ensure(cfg: Config, llm: LLM, script: Script, d: Path, db=None, feedback: list[str] = ()) -> dict:
    """The title plan for this script, cached in title_plan.json (re-planned when the script changes or with
    feedback). Writes title_plan.md for you."""
    from . import script as script_stage
    from . import scorer
    path = d / "title_plan.json"
    key = script_stage.voice_hash(script) + script.title
    cached = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    # A failed plan is saved for the report but never reused: the next call tries again (an outage is temporary).
    if cached and cached.get("key") == key and not feedback and cached.get("status") != "error":
        return cached
    measured = measured_titles(cfg, db) if db is not None else ""
    plan, err = scorer.attempt(cfg, "Title plan", lambda: propose(cfg, llm, script, measured, feedback),
                               lambda p: plan_problems(cfg, p))
    if plan is None:
        result = {"key": key, "status": "error", "error": err, "candidates": [], "top5": [], "recommended": None, "ab": []}
    else:
        result = {"key": key, **select(cfg, plan, script, competition(cfg, plan.search_phrases))}
    d.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    write_report(cfg, result, d / "title_plan.md")
    return result


def top_titles(result: dict) -> list[str]:
    """Recommended first, then the rest of the top five."""
    by = {c["index"]: c for c in result.get("candidates", [])}
    order = ([result["recommended"]] if result.get("recommended") is not None else []) + \
        [i for i in result.get("top5", []) if i != result.get("recommended")]
    return [by[i]["title"] for i in order if i in by]


def ab_titles(result: dict) -> list[dict]:
    by = {c["index"]: c for c in result.get("candidates", [])}
    return [by[i] for i in result.get("ab", []) if i in by]


def write_report(cfg: Config, r: dict, path: Path) -> None:
    out = ["# Title plan", "", r.get("note", ""), ""]
    if r.get("status") == "error":
        path.write_text("\n".join(out + [f"**Not planned:** {r['error']}"]) + "\n", encoding="utf-8")
        return
    a, seo = r["analysis"], r["seo"]
    out += ["## 1. Video analysis", "", f"- Central topic: {a['central_topic']}", f"- Audience question: {a['audience_question']}",
            f"- Most surprising discovery: {a['surprising_discovery']}", f"- Strongest curiosity angle: {a['curiosity_angle']}",
            f"- Misconception challenged: {a['misconception'] or 'none'}", f"- Payoff: {a['payoff']}",
            f"- Primary keyword: {a['primary_keyword']}", "", "## 2. Candidates", "",
            "| # | Title | Strategy | Trigger | Score | Weakness / better version | Usable |", "|---|---|---|---|---|---|---|"]
    for c in r["candidates"]:
        fix = c["weakness"] + (f" → *{c['improved']}*" if c["improved"] else "")
        out.append(f"| {c['index'] + 1} | {c['title']} | {c['strategy']} | {c['trigger']} | {c['score']:g} ({c['band']}) | "
                   f"{fix} | {'yes' if c['eligible'] else 'NO: ' + '; '.join(c['problems'])} |".replace("\n", " "))
    by = {c["index"]: c for c in r["candidates"]}
    out += ["", "## 3. Top five", ""]
    for k, i in enumerate(r["top5"], 1):
        c = by[i]
        out.append(f"{k}. **{c['title']}** ({c['score']:g}): {c['trigger']}. Backed by lines {c['supported_by_lines']}. "
                   f"Weakness: {c['weakness']}")
    if r["recommended"] is not None:
        c = by[r["recommended"]]
        out += ["", "## 4. Recommendation", "", f"**{c['title']}** ({c['score']:g}/100, {c['strategy']})", "",
                f"- Why: {c['trigger']}", f"- Accuracy: {c['accuracy_note']} (lines {c['supported_by_lines']})",
                f"- Thumbnail to pair: {c['thumbnail_idea']}",
                "- Scores: " + ", ".join(f"{s['criterion']} {s['score']} ({s['reason']})" for s in c["scores"])]
    out += ["", "## 5. A/B tests (title + thumbnail)", ""]
    out += [f"- **{by[i]['title']}** ({by[i]['strategy']}): hypothesis: {by[i]['trigger']}. Thumbnail: {by[i]['thumbnail_idea']}. "
            f"Risk: {by[i]['weakness']}" for i in r["ab"]]
    out += ["", "Test the first pair first in YouTube Studio's Test & Compare. Judge on impressions, CTR, watch time, "
            "average view duration, retention, traffic source and new vs returning viewers together, and only after enough "
            "impressions to be conclusive; never on CTR alone.", "", "## 6. SEO", "",
            f"- Primary keyword: {seo['primary_keyword']}", f"- Secondary: {', '.join(seo['secondary_keywords'])}",
            f"- Search phrases: {', '.join(seo['search_phrases'])}", f"- Opening sentence: {seo['opening_sentence']}",
            "- Search volume: not available (the YouTube API doesn't provide it); the search score is a judgement.", "",
            "### What already ranks", "", r["competition"].get("note", "")]
    for phrase, p in r["competition"].get("phrases", {}).items():
        if "error" in p:
            out.append(f"- \"{phrase}\": not checked ({p['error']})")
            continue
        out.append(f"- \"{phrase}\": median {p['median_views']:,} views; top: " +
                   "; ".join(f"{x['title']} ({x['views']:,})" for x in p["results"][:3]))
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def _fake(cfg: Config, script: Script) -> TitlePlan:
    """DRY_RUN only: a full, valid plan so the flow runs end to end."""
    names = list(spec(cfg)["scoring"])
    words = ["Why Glass Breaks Strangely", "What Hides Under the Ocean", "The Signal Nobody Heard", "Shadows That Move First",
             "How a Clock Lies", "Inside a Silent Engine", "Rivers That Run Uphill", "The Mirror Test Failed",
             "A Bridge Built on Sand", "One Seed, Ten Thousand Years", "Storms We Cannot Predict", "The Needle in Orbit",
             "Lanterns at the Seafloor", "When Harbors Disappear", "A Comet Made of Ice", "The Orchard Experiment",
             "Valleys Carved Overnight", "Inside the Coldest Furnace", "Why Compasses Drift", "Light Split Seven Ways"]
    strategies = [k for k, v in spec(cfg)["mix"].items() for _ in range(v)]
    return TitlePlan(
        analysis=TitleAnalysis(central_topic="dry run", audience_question="dry run?", surprising_discovery="dry run",
                               curiosity_angle="dry run", misconception="", payoff="dry run", primary_keyword="dry run"),
        candidates=[TitleCandidate(title=w, strategy=st, trigger="curiosity",
                                   scores=[ThumbScore(criterion=c, score=8 - (k % 3), reason="dry run") for c in names],
                                   weakness="dry run", improved="", supported_by_lines=[0], misleading=False,
                                   accuracy_note="dry run", thumbnail_idea="dry run")
                    for k, (w, st) in enumerate(zip(words, strategies))],
        secondary_keywords=["dry run"], search_phrases=["dry run"], opening_sentence=script.title)

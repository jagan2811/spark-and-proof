"""The channel's niche configuration (config/niche.yaml): loaded once, validated, and read through these helpers so
every stage (ideas, brief, script, scoring, fact check, packaging, Shorts, review, analytics) follows the same
identity and editorial rules. Nothing else should hard-code the channel name, audience, tone or limits.

`normalize` also accepts the older, flatter niche.yaml (audience and tone as plain text, no format limits, no
research policy) and fills documented defaults, so an old file still loads.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from statistics import median

BRAND = {"channel_name": "Spark and Proof", "channel_handle": "@SparkAndProof", "tagline": "Science, explained with evidence."}
PILLARS = ("how_it_works", "science_breakthroughs", "space_and_earth", "ai_and_future")
EVIDENCE_LEVELS = ("established_fact", "strong_supporting_evidence", "preliminary_finding", "scientific_hypothesis",
                   "researcher_interpretation", "future_speculation")
UNCERTAIN_LEVELS = {"preliminary_finding", "scientific_hypothesis", "researcher_interpretation", "future_speculation"}
SOURCE_TYPES = ("peer_reviewed_research", "official_scientific_agencies", "systematic_reviews_and_meta_analyses",
                "reputable_scientific_publications", "established_news_organizations", "preprint", "other")
FRAMEWORK = ("spark", "stakes", "context", "investigation", "turning_point", "deeper_explanation", "limitations",
             "proof", "closing_thought")
HEDGES = re.compile(r"\b(may|might|could|suggests?|suggested|early|preliminary|not yet|unknown|uncertain|unclear|"
                    r"hypothes\w+|possibly|perhaps|likely|unproven|no one knows|nobody knows|remains? to be|debated?)\b", re.I)

DEFAULTS = {
    "positioning": {"spark": "Ask a genuinely surprising scientific or technological question.",
                    "investigation": "Follow the research, experiments, engineering and discoveries that help answer it.",
                    "proof": "Explain what the evidence actually demonstrates, what remains uncertain and why it matters.",
                    "principles": [], "suspense_rule": "Never manufacture suspense with exaggerated claims."},
    "pillar_rules": [],
    "pillar_distribution": {"tracking_window": 30, "basis": "published_videos", "count_rejected_ideas": False,
                            "count_unpublished_ideas": False, "allow_performance_adjustments": False,
                            "min_sample": 6, "tolerance": 0.10},
    "discovery": {"search_terms": {}},
    "topic_scoring": {"criteria": {
        "audience_curiosity": {"weight": 20, "guide": "Would the audience genuinely want the answer?"},
        "research_credibility": {"weight": 20, "guide": "Is credible research behind it?"},
        "storytelling_potential": {"weight": 15, "guide": "Is there a mystery, an investigation and a turning point?"},
        "novelty": {"weight": 15, "guide": "Is it meaningfully different from competing videos?"},
        "visual_potential": {"weight": 10, "guide": "Can it be shown?"},
        "audience_relevance": {"weight": 10, "guide": "Does it connect to the viewer's world?"},
        "evergreen_value": {"weight": 5, "guide": "Will it still be worth watching in two years?"},
        "timeliness": {"weight": 5, "guide": "Is there a recent reason to make it now?"}},
        "min_research_credibility": 5, "balance_bonus": 5},
    "storytelling": {"framework": [{"id": f, "does": ""} for f in FRAMEWORK], "rules": [],
                     "first_heading": "The Spark", "last_heading": "The Proof"},
    "research": {"source_hierarchy": list(SOURCE_TYPES[:5]), "claim_verification": "required",
                 "preprint_policy": "Preprints must be explicitly identified as not yet peer-reviewed.",
                 "single_study_policy": "Do not present a single study as established scientific consensus.",
                 "conflicting_evidence_policy": "Explain credible disagreements and limitations.",
                 "unverifiable_claim_policy": "Find stronger evidence, hedge it, or remove it."},
    "evidence_levels": {lvl: "" for lvl in EVIDENCE_LEVELS},
    "editorial_restrictions": [],
    "medical_policy": "",
    "sensitive_review": [],
    "packaging": {"title": {
        "principles": [], "max_chars": 60, "banned_phrases": ["scientists are shocked", "you won't believe"],
        "mix": {"curiosity": 4, "mystery": 4, "unexpected": 3, "how_it_works": 3, "consequence": 3, "counterintuitive": 3},
        "scoring": {"curiosity": {"weight": 25, "guide": "Curiosity and click appeal."}, "clarity": {"weight": 15, "guide": "Topic clarity."},
                    "appeal": {"weight": 15, "guide": "Emotional or intellectual appeal."},
                    "relevance": {"weight": 15, "guide": "Audience relevance."}, "originality": {"weight": 10, "guide": "Originality."},
                    "search": {"weight": 10, "guide": "Search relevance (judged)."},
                    "thumbnail": {"weight": 10, "guide": "Thumbnail compatibility."}},
        "bands": [[90, "exceptional"], [80, "strong"], [70, "good"], [60, "needs work"], [0, "weak: reject"]], "min_score": 60},
        "restrictions": [], "note": "", "thumbnail": {
        "principles": [], "approaches": ["mystery", "unexpected", "scale", "hidden_world", "consequence"], "max_words": 4,
        "style": "Premium cinematic documentary, one dominant subject, the left side darker and uncluttered for text.",
        "negative": "text, letters, numbers, logos, watermarks, arrows, circles, cartoon style, clutter",
        "scoring": {"impact": {"weight": 15, "guide": "Immediate visual impact."}, "curiosity": {"weight": 20, "guide": "Curiosity gap."},
                    "mobile": {"weight": 15, "guide": "Mobile readability."}, "clarity": {"weight": 15, "guide": "Topic clarity."},
                    "appeal": {"weight": 10, "guide": "Emotional or intellectual appeal."},
                    "simplicity": {"weight": 10, "guide": "Visual simplicity."},
                    "synergy": {"weight": 10, "guide": "Title-thumbnail synergy."}, "brand": {"weight": 5, "guide": "Brand consistency."}},
        "bands": [[90, "exceptional"], [80, "strong"], [70, "good"], [60, "weak"], [0, "reject"]], "min_score": 60}},
    "shorts": {"enabled": True, "source": "flagship_videos", "purpose": [], "principles": []},
}

# Editorial red lines checked in code on ideas, scripts and packaging. Explaining medical research is fine; telling
# the viewer what to take is not.
RED_LINES = {
    "personalized medical advice": re.compile(
        r"\b(you should|you must|we recommend|i recommend|start|stop|try)\s+(taking|take|using|use)\b[^.?!]{0,40}"
        r"\b(medic\w*|drugs?|pills?|supplements?|doses?|dosage|treatments?|vitamins?)\b"
        r"|\b(ask|tell) your doctor (to|for)\b|\bthe (right|best) (dose|treatment) for you\b", re.I),
    "unsupported health claims": re.compile(r"\b(proven|guaranteed|miracle)\s+(cure|treatment|remedy)\b|\bcures? (cancer|diabetes|alzheimer'?s)\b", re.I),
    "investment advice": re.compile(r"\b(buy|sell|short)\s+(the\s+)?(stocks?|shares?|crypto\w*)\b|\byou should invest\b|"
                                    r"\binvest (in|your money)\b|\bprice target\b|\bstock tip\b|\bfinancial advice\b", re.I),
    "election predictions": re.compile(r"\b(will|is going to|are going to)\s+win\s+the\s+(\d{4}\s+)?(election|presidency|vote|primary)\b", re.I),
    "fear-based clickbait": re.compile(r"\bshocking\b|\byou won'?t believe\b|\bdoctors hate\b|\bbefore it'?s too late\b|"
                                       r"\bact now\b|\bterrifying truth\b", re.I),
    "guaranteed predictions about future technology": re.compile(r"\b(will definitely|is guaranteed to|will certainly)\s+"
                                                                 r"(replace|change|end|cure|solve)\b", re.I),
}
WRONG_BRAND = re.compile(r"spark\s*(?:&amp;|&|\+|n'|'n')\s*proof|@spark[\s_-]+and[\s_-]*proof", re.I)
NAME_ANY_CASE = re.compile(r"\bspark and proof\b", re.I)
PREPRINT = re.compile(r"arxiv|biorxiv|medrxiv|chemrxiv|ssrn|research ?square|preprints?\.org|\bpreprint\b", re.I)
PREPRINT_SAID = re.compile(r"\bpreprint\b|not (yet )?(been )?peer[- ]reviewed|before peer review|awaiting peer review|"
                           r"hasn'?t (yet )?been peer[- ]reviewed|yet to be peer[- ]reviewed", re.I)
SOURCE_DOMAINS = [   # (pattern, source type), first match wins
    (PREPRINT, "preprint"),
    (re.compile(r"cochrane|systematic review|meta-analys", re.I), "systematic_reviews_and_meta_analyses"),
    (re.compile(r"doi\.org|nature\.com|science\.org|sciencemag|cell\.com|thelancet|nejm\.org|pnas\.org|plos|"
                r"springer|wiley|elsevier|sciencedirect|academic\.oup|iop\.org|aps\.org|acs\.org|bmj\.com|jama|"
                r"pubmed|ncbi\.nlm|journal", re.I), "peer_reviewed_research"),
    (re.compile(r"nasa\.gov|noaa\.gov|esa\.int|nih\.gov|cdc\.gov|who\.int|usgs\.gov|nist\.gov|metoffice|ipcc|"
                r"cern\.ch|jaxa|\.gov\b|\.gov/|agency|institute", re.I), "official_scientific_agencies"),
    (re.compile(r"quantamagazine|scientificamerican|newscientist|nationalgeographic|smithsonian|sciencenews|"
                r"physicsworld|spectrum\.ieee|technologyreview|arstechnica|theconversation|livescience|space\.com", re.I),
     "reputable_scientific_publications"),
    (re.compile(r"reuters|apnews|bbc\.|nytimes|theguardian|washingtonpost|ft\.com|economist|npr\.org|wsj\.com", re.I),
     "established_news_organizations"),
]
# A published venue named alongside an arXiv (or similar) link: the paper was peer-reviewed; the link is a free copy.
VENUE = re.compile(r"\b(neurips|nips|icml|iclr|aaai|ijcai|acl|emnlp|naacl|cvpr|iccv|eccv|siggraph|chi|kdd|"
                   r"proceedings|conference on|journal|transactions on|communications of the acm|"
                   r"nature|science|cell|the lancet|nejm|pnas|physical review|annals of|published in|peer[- ]reviewed)\b", re.I)


def is_preprint(source: str) -> bool:
    """A preprint server or the word preprint, unless the citation also names where the paper was peer-reviewed."""
    return bool(PREPRINT.search(source or "")) and not VENUE.search(source or "")


FAKE_SOURCE = re.compile(r"example\.(com|org)|lorem ipsum|placeholder|\bxx+\b|\b(n\.d\.|tbd|todo)\b|unknown source|"
                         r"\bcitation needed\b", re.I)


# ---------------------------------------------------------------- loading and validation

def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def normalize(raw: dict) -> dict:
    """The niche config with every section present: older files get documented defaults, plain-text audience and
    tone become structured, and text values lose stray whitespace (YAML folding adds a trailing newline)."""
    n = _merge(DEFAULTS, raw or {})
    for k in ("channel_name", "channel_handle", "tagline", "signature_outro", "language"):
        if isinstance(n.get(k), str):
            n[k] = " ".join(n[k].split())
    n.setdefault("channel_handle", BRAND["channel_handle"])
    if isinstance(n.get("audience"), str):   # legacy: one paragraph
        n["audience"] = {"primary": {"description": " ".join(n["audience"].split())}}
    if isinstance(n.get("tone"), str):       # legacy: one paragraph
        n["tone"] = {"voice": " ".join(n["tone"].split()), "use": [], "avoid": []}
    f = n.setdefault("format", {})
    wpm = f.get("words_per_minute") or 145
    f.setdefault("min_minutes", round(f.get("target_minutes", 14) * 0.75, 1))
    f.setdefault("max_minutes", round(f.get("target_minutes", 14) * 1.3, 1))
    f.setdefault("hook_max_words", 40)
    f.setdefault("hook_target_seconds", round(f["hook_max_words"] * 60 / wpm / 1.1))   # legacy: derived, so consistent
    for p in (n.get("pillars") or {}).values():
        if isinstance(p, dict):
            p.setdefault("label", ""), p.setdefault("brief", ""), p.setdefault("search_terms", []), p.setdefault("central_question", "")
    return n


def problems(n: dict) -> list[str]:
    """Everything wrong with a (normalized) niche config. get_config refuses to start on any of these."""
    out = []
    for k, want in BRAND.items():
        if n.get(k) != want:
            out.append(f"{k} must be {want!r} (got {n.get(k)!r})")
    outro = n.get("signature_outro") or ""
    if not outro or BRAND["channel_name"] not in outro or "subscribe" not in outro.lower():
        out.append("signature_outro must name Spark and Proof and ask viewers to subscribe")
    for k in ("channel_name", "tagline", "signature_outro"):
        if WRONG_BRAND.search(str(n.get(k, ""))):
            out.append(f"{k} uses a wrong form of the channel name")
    if not n.get("language"):
        out.append("language is missing")
    pillars = n.get("pillars") or {}
    if set(pillars) != set(PILLARS):
        out.append(f"pillars must be exactly {list(PILLARS)} (got {sorted(pillars)})")
    shares = [p.get("share") for p in pillars.values() if isinstance(p, dict)]
    if any(not isinstance(s, (int, float)) or isinstance(s, bool) or not 0 < s < 1 for s in shares):
        out.append("every pillar share must be a number between 0 and 1")
    elif abs(sum(shares) - 1.0) > 1e-6:
        out.append(f"pillar shares sum to {sum(shares):.3f}, not 1.0")
    out += [f"pillar {k} has no brief" for k, p in pillars.items() if isinstance(p, dict) and not p.get("brief")]
    out += [f"pillar rule for unknown pillar {r.get('pillar')!r}" for r in n.get("pillar_rules", []) if r.get("pillar") not in PILLARS]
    f = n.get("format") or {}
    ints = ("target_minutes", "min_minutes", "max_minutes", "words_per_minute", "hook_max_words", "hook_target_seconds")
    if any(not isinstance(f.get(k), (int, float)) or isinstance(f.get(k), bool) or f[k] <= 0 for k in ints):
        out.append(f"format needs positive numbers for {', '.join(ints)}")
    else:
        if not f["min_minutes"] <= f["target_minutes"] <= f["max_minutes"]:
            out.append("format: min_minutes <= target_minutes <= max_minutes")
        if not 100 <= f["words_per_minute"] <= 220:
            out.append(f"format: words_per_minute {f['words_per_minute']} is not a speaking pace")
        fits = f["words_per_minute"] * f["hook_target_seconds"] / 60
        if f["hook_max_words"] > round(fits * 1.15):
            out.append(f"format: hook_max_words {f['hook_max_words']} is longer than {f['hook_target_seconds']} s at "
                       f"{f['words_per_minute']} wpm (about {fits:.0f} words)")
    levels = n.get("evidence_levels") or {}
    if set(levels) != set(EVIDENCE_LEVELS):
        out.append(f"evidence_levels must be exactly {list(EVIDENCE_LEVELS)}")
    hierarchy = (n.get("research") or {}).get("source_hierarchy") or []
    out += [f"research.source_hierarchy: unknown source type {s!r}" for s in hierarchy if s not in SOURCE_TYPES]
    if not hierarchy:
        out.append("research.source_hierarchy is empty")
    if (n.get("research") or {}).get("claim_verification") != "required":
        out.append("research.claim_verification must be 'required'")
    banned = n.get("banned_topics")
    if not isinstance(banned, list) or not banned or not all(isinstance(b, str) and b.strip() for b in banned):
        out.append("banned_topics must be a non-empty list of text")
    crit = ((n.get("topic_scoring") or {}).get("criteria")) or {}
    weights = [c.get("weight") for c in crit.values()]
    if not crit or any(not isinstance(w, (int, float)) or isinstance(w, bool) or w <= 0 for w in weights):
        out.append("topic_scoring.criteria need positive weights")
    elif abs(sum(weights) - 100) > 1e-6:
        out.append(f"topic_scoring weights sum to {sum(weights)}, not 100")
    if "research_credibility" not in crit:
        out.append("topic_scoring needs a research_credibility criterion")
    frame = [b.get("id") for b in (n.get("storytelling") or {}).get("framework", [])]
    out += [f"storytelling.framework: unknown beat {b!r}" for b in frame if b not in FRAMEWORK]
    if frame and ("spark" not in frame or "proof" not in frame):
        out.append("storytelling.framework needs spark and proof")
    m = n.get("market_research")
    if m is not None:
        if m.get("usage") != "business_planning_only":
            out.append("market_research.usage must be business_planning_only")
        if m.get("verified") is not False and not isinstance(m.get("verified"), bool):
            out.append("market_research.verified must be true or false")
        if not isinstance(m.get("reported_median_rpm_usd"), (int, float)) or m["reported_median_rpm_usd"] < 0:
            out.append("market_research.reported_median_rpm_usd must be a non-negative number")
        if not re.fullmatch(r"\d{4}-\d{2}", str(m.get("report_date", ""))):
            out.append("market_research.report_date must be YYYY-MM")
    ti = (n.get("packaging") or {}).get("title") or {}
    tiw = [c.get("weight") for c in (ti.get("scoring") or {}).values()]
    if not tiw or any(not isinstance(w, (int, float)) or isinstance(w, bool) or w <= 0 for w in tiw) or abs(sum(tiw) - 100) > 1e-6:
        out.append("packaging.title.scoring weights must be positive and sum to 100")
    mix = ti.get("mix") or {}
    if not mix or any(not isinstance(v, int) or v < 1 for v in mix.values()) or sum(mix.values()) < 10:
        out.append("packaging.title.mix needs whole numbers adding up to at least 10 titles")
    if not isinstance(ti.get("max_chars"), int) or not 30 <= ti["max_chars"] <= 100:
        out.append("packaging.title.max_chars must be 30-100 (YouTube allows 100)")
    th = (n.get("packaging") or {}).get("thumbnail") or {}
    tw = [c.get("weight") for c in (th.get("scoring") or {}).values()]
    if not tw or any(not isinstance(w, (int, float)) or isinstance(w, bool) or w <= 0 for w in tw) or abs(sum(tw) - 100) > 1e-6:
        out.append("packaging.thumbnail.scoring weights must be positive and sum to 100")
    if not isinstance(th.get("max_words"), int) or not 0 <= th["max_words"] <= 6:
        out.append("packaging.thumbnail.max_words must be 0-6")
    if len(set(th.get("approaches") or [])) < 5:
        out.append("packaging.thumbnail.approaches needs at least 5 different approaches")
    if (n.get("pillar_distribution") or {}).get("allow_performance_adjustments"):
        out.append("pillar_distribution.allow_performance_adjustments must stay false (shares are set by you)")
    return out


# ---------------------------------------------------------------- prompt text, from the config only

def audience_text(n: dict) -> str:
    a = n.get("audience") or {}
    if isinstance(a, str):
        return a
    parts = [a.get("primary", {}).get("description", "")]
    if a.get("secondary"):
        parts.append("Also: " + a["secondary"].get("description", ""))
    if a.get("knowledge_level"):
        parts.append("Knowledge: " + a["knowledge_level"])
    if a.get("interests"):
        parts.append("Interests: " + ", ".join(a["interests"]) + ".")
    if a.get("viewer_expectation"):
        parts.append("Goal: " + a["viewer_expectation"])
    return " ".join(p for p in parts if p)


def tone_text(n: dict) -> str:
    t = n.get("tone") or {}
    if isinstance(t, str):
        return t
    return (t.get("voice", "") + (f" Use: {', '.join(t['use'])}." if t.get("use") else "")
            + (f" Avoid: {', '.join(t['avoid'])}." if t.get("avoid") else "")
            + (f" {n['positioning']['suspense_rule']}" if (n.get("positioning") or {}).get("suspense_rule") else ""))


def editorial_text(n: dict) -> str:
    return (f"Never propose or write: {', '.join(n['format'].get('avoid', []) + n.get('banned_topics', []))}. "
            f"Never include: {', '.join(n.get('editorial_restrictions', []))}. " + (n.get("medical_policy") or ""))


def positioning_text(n: dict) -> str:
    p = n.get("positioning") or {}
    return (f"Every video keeps the channel's promise. Spark: {p.get('spark', '')} Investigation: {p.get('investigation', '')} "
            f"Proof: {p.get('proof', '')}" + (" Principles: " + " ".join(p["principles"]) if p.get("principles") else ""))


def style_guide() -> str:
    """config/style_guide.md: the channel's writing style, read by the writer and by every script judge."""
    from .config import CONFIG_DIR
    f = CONFIG_DIR / "style_guide.md"
    return f.read_text(encoding="utf-8").strip() if f.exists() else ""


def storytelling_text(n: dict) -> str:
    s = n.get("storytelling") or {}
    beats = "\n".join(f"- {b['id']}: {b.get('does', '')}" for b in s.get("framework", []))
    return ("Storytelling framework (a flexible order of beats, not a template: use the beats this topic needs, at the "
            f"length it needs):\n{beats}\n" + "\n".join(f"- {r}" for r in s.get("rules", [])))


def evidence_text(n: dict) -> str:
    r, levels = n.get("research") or {}, n.get("evidence_levels") or {}
    return ("Sources, strongest first: " + ", ".join(r.get("source_hierarchy", [])) + ". "
            + " ".join(str(r.get(k, "")) for k in ("preprint_policy", "single_study_policy", "conflicting_evidence_policy",
                                                    "unverifiable_claim_policy"))
            + "\nMatch the wording to how strong the evidence is:\n"
            + "\n".join(f"- {k}: \"{v}\"" for k, v in levels.items() if v))


def packaging_text(n: dict) -> str:
    p = n.get("packaging") or {}
    return (f"Titles: {', '.join(p.get('title', {}).get('principles', []))}. Thumbnails: "
            f"{', '.join(p.get('thumbnail', {}).get('principles', []))}. Never: {', '.join(p.get('restrictions', []))}. "
            + p.get("note", ""))


def pillar_text(n: dict) -> str:
    rules = "\n".join(f"- {r['pillar']}: {r['when']}" for r in n.get("pillar_rules", []))
    briefs = "\n".join(f"- {k} ({p.get('label', '')}): {p['brief']} Central question: {p.get('central_question', '')}"
                       for k, p in n["pillars"].items())
    return (f"Pillars:\n{briefs}\nEvery idea has exactly one primary pillar, chosen by its central question and "
            f"narrative purpose, not by keywords. When several fit, these rules decide, in order:\n{rules}")


# ---------------------------------------------------------------- numbers derived from the config

PACE_FILE = "narration_pace.json"


def measured_wpm(cfg) -> float | None:
    """The narrator's real pace, from recorded videos (words per minute of speech, the intro excluded). None until
    at least two videos have been voiced."""
    path = Path(cfg.db_path).parent / PACE_FILE
    try:
        samples = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    except json.JSONDecodeError:
        return None
    values = [s["wpm"] for s in samples if 90 <= s.get("wpm", 0) <= 230]
    return round(median(values), 1) if len(values) >= 2 else None


def record_pace(cfg, video_id: int, words: int, timings: dict) -> float | None:
    """Store one recorded video's measured pace (keeps the last 20)."""
    seconds = timings.get("duration", 0) - (timings.get("intro") or {}).get("seconds", 0)
    if seconds <= 30 or words <= 0:
        return None
    wpm = round(words / seconds * 60, 1)
    path = Path(cfg.db_path).parent / PACE_FILE
    try:
        samples = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    except json.JSONDecodeError:
        samples = []
    samples = [s for s in samples if s.get("video") != video_id] + [{"video": video_id, "wpm": wpm}]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(samples[-20:]), encoding="utf-8")
    return wpm


def word_targets(cfg) -> dict:
    """Spoken-word targets from the narration pace: the measured pace once known, else words_per_minute."""
    f = cfg.niche["format"]
    wpm = measured_wpm(cfg) or f["words_per_minute"]
    return {"wpm": wpm, "measured": measured_wpm(cfg) is not None, "target": round(f["target_minutes"] * wpm),
            "min": round(f["min_minutes"] * wpm), "max": round(f["max_minutes"] * wpm),
            "hook_target": round(f["hook_target_seconds"] * wpm / 60), "hook_max": f["hook_max_words"]}


# ---------------------------------------------------------------- pillars

def classify(n: dict, question: str) -> str | None:
    """The pillar the tie-break rules give a central question, or None when no rule matches. Used to check the
    planner's choice and as a fallback; the planner decides from the narrative purpose."""
    q = f" {question.lower()} "
    for rule in n.get("pillar_rules", []):
        if any(re.search(rf"(?<![a-z]){re.escape(s.lower())}(?![a-z])", q) for s in rule.get("subjects", [])):
            return rule["pillar"]
    return None


def distribution(cfg, db) -> dict:
    """Actual pillar mix of the most recent published videos against the targets. Rejected ideas and unpublished
    proposals never count; with fewer than min_sample videos the mix is reported but no pillar is called over or
    under. Shares never change automatically."""
    from .db import Status
    n = cfg.niche
    d = n["pillar_distribution"]
    published = [v for v in db.all() if v["status"] == Status.SCHEDULED and v.get("youtube_id")]
    published = sorted(published, key=lambda v: v.get("publish_at") or v.get("updated_at") or "")[-d["tracking_window"]:]
    total = len(published)
    rows = {}
    for p, spec in n["pillars"].items():
        count = sum(v["pillar"] == p for v in published)
        actual = count / total if total else 0.0
        gap = round(spec["share"] - actual, 3)
        status = "too few videos" if total < d["min_sample"] else (
            "under" if gap > d["tolerance"] else "over" if gap < -d["tolerance"] else "on target")
        rows[p] = {"target": spec["share"], "count": count, "actual": round(actual, 3), "gap": gap, "status": status}
    return {"published": total, "window": d["tracking_window"], "pillars": rows}


# ---------------------------------------------------------------- editorial and source checks

def red_lines(text: str) -> list[str]:
    """Banned content found in text: personalized medical or investment advice, election predictions, unsupported
    health claims, fear-bait, guaranteed predictions. Explaining research is not flagged."""
    return [name for name, rx in RED_LINES.items() if rx.search(text or "")]


def brand_problems(n: dict, text: str) -> list[str]:
    out = [f"wrong form of the channel name: {m.group(0)!r}" for m in WRONG_BRAND.finditer(text or "")]
    out += [f"channel name written {m.group(0)!r}, not {n['channel_name']!r}" for m in NAME_ANY_CASE.finditer(text or "")
            if m.group(0) != n["channel_name"]]
    for h in re.findall(r"@\w+", text or ""):
        if h.lower() == n["channel_handle"].lower() and h != n["channel_handle"]:
            out.append(f"handle written {h!r}, not {n['channel_handle']!r}")
    return out


def source_type(source: str) -> str:
    if PREPRINT.search(source or "") and not is_preprint(source):
        return "peer_reviewed_research"   # a free arXiv copy of a paper published at a named venue
    return next((kind for rx, kind in SOURCE_DOMAINS if rx.search(source or "")
                 and (kind != "preprint" or is_preprint(source))), "other")


LINK = re.compile(r"https?://\S+\.\S+|doi:\s*10\.|\b10\.\d{4,}/")


def has_link(source: str) -> bool:
    """A URL or a DOI: something a reader, or the fact check, can open."""
    return bool(LINK.search(source or ""))


def source_problems(sources: list[str]) -> list[str]:
    """Citations that can't be real or can't be checked: empty, placeholder, or with neither a URL/DOI nor a named
    publication and title."""
    out = []
    for s in sources:
        text = (s or "").strip()
        if not text:
            out.append("an empty source")
        elif FAKE_SOURCE.search(text):
            out.append(f"a placeholder or invented-looking source: {text[:80]}")
        elif not has_link(text) and len(re.findall(r"[A-Za-z]{3,}", text)) < 4:
            out.append(f"a source with no URL or DOI and too little detail to find: {text[:80]}")
    return out


def preprint_problems(sources: list[str], narration: str) -> list[str]:
    """If the script rests on a preprint, the narration must say it isn't peer-reviewed yet."""
    pre = [s for s in sources if is_preprint(s)]
    if pre and not PREPRINT_SAID.search(narration or ""):
        return [f"{len(pre)} source(s) are preprints ({pre[0][:60]}), but the narration never says they are not yet peer-reviewed"]
    return []


def uncertainty_problems(levels: list[str], narration: str) -> list[str]:
    """When the evidence includes uncertain findings, the script must say so somewhere."""
    unsure = [l for l in levels if l in UNCERTAIN_LEVELS]
    if unsure and not HEDGES.search(narration or ""):
        return [f"{len(unsure)} claim(s) are {unsure[0].replace('_', ' ')} or weaker, but the narration states everything as certain"]
    return []


def sensitive(n: dict, text: str) -> bool:
    return any(re.search(rf"\b{re.escape(w)}", text or "", re.I) for w in n.get("sensitive_review", []))

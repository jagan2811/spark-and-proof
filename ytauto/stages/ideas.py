"""Stage 1: find outlier videos in the niche and turn them into idea proposals."""
from __future__ import annotations

import difflib
import itertools
import json
import re
from datetime import datetime, timedelta, timezone

import requests

from .. import niche, quota
from ..config import Config, env
from ..db import DB, Status
from ..llm import LLM
from ..schemas import IdeaProposal, IdeaSlate

YT_API = "https://www.googleapis.com/youtube/v3"


def _get(path: str, **params) -> dict:
    """One YouTube Data API call with the research key. Raises quota.QuotaExhausted (without calling) while the daily
    quota is known to be used up, and records it when YouTube says so."""
    quota.check()
    params["key"] = env("YOUTUBE_API_KEY", required=True)
    r = requests.get(f"{YT_API}/{path}", params=params, timeout=30)
    try:
        r.raise_for_status()
    except requests.HTTPError as e:
        if quota.is_quota_error(e):
            raise quota.exhausted() from e
        raise
    return r.json()


def search_plan(cfg: Config) -> list[tuple[str, str, str]]:
    """(pillar or "", discovery category or "pillar", search) for every YouTube search, pillar terms and discovery
    terms interleaved so a small quota still covers both, capped at ideas.max_searches."""
    n = cfg.niche
    def rotate(groups: list[list]) -> list:   # one from each group in turn, so every pillar and category gets searched
        return [x for row in itertools.zip_longest(*groups) for x in row if x is not None]
    pillar_terms = rotate([[(p, "pillar", t) for t in spec.get("search_terms", [])] for p, spec in n["pillars"].items()])
    discovery = rotate([[("", cat, t) for t in terms] for cat, terms in (n["discovery"].get("search_terms") or {}).items()])
    mixed = [x for pair in zip(pillar_terms, discovery) for x in pair]
    mixed += pillar_terms[len(discovery):] + discovery[len(pillar_terms):]
    return mixed[: cfg.settings["ideas"]["max_searches"]]


def find_outliers(cfg: Config) -> list[dict]:
    """Recent videos whose views beat their channel's subscriber count by `outlier_ratio`, found through the
    pillars' searches and the discovery categories (scientific, engineering, curiosity, emerging technology).

    Quota: one search.list (100 units) per term, plus 1 unit per 50 videos/channels.
    """
    if cfg.dry_run:
        return _fake_signals()
    if not env("YOUTUBE_API_KEY"):   # never fall back to the sample videos: ideas would rest on research that isn't real
        raise RuntimeError("YOUTUBE_API_KEY is not set, so there are no research signals to ground ideas in. "
                           "Add it to .env (see .env.example).")
    s = cfg.settings["ideas"]
    after = (datetime.now(timezone.utc) - timedelta(days=s["lookback_days"])).strftime("%Y-%m-%dT%H:%M:%SZ")
    found: dict[str, tuple[str, str]] = {}  # video id -> (pillar the search was for, discovery category)
    for pillar, kind, term in search_plan(cfg):
        res = _get("search", part="id", q=term, type="video", order="viewCount",
                   publishedAfter=after, maxResults=15, relevanceLanguage=cfg.niche["language"])
        for item in res.get("items", []):
            found.setdefault(item["id"]["videoId"], (pillar, kind))

    videos = []
    ids = list(found)
    for i in range(0, len(ids), 50):
        videos += _get("videos", part="snippet,statistics,contentDetails", id=",".join(ids[i:i + 50]))["items"]
    channel_ids = list({v["snippet"]["channelId"] for v in videos})
    subs = {}
    for i in range(0, len(channel_ids), 50):
        for c in _get("channels", part="statistics", id=",".join(channel_ids[i:i + 50]))["items"]:
            if c["statistics"].get("hiddenSubscriberCount"):
                continue   # unknown size: its ratio would be views / 1000, an outlier by construction
            subs[c["id"]] = int(c["statistics"].get("subscriberCount", 0) or 0)

    signals = []
    now = datetime.now(timezone.utc)
    for v in videos:
        if v["snippet"]["channelId"] not in subs:
            continue
        seconds = iso_seconds(v["contentDetails"].get("duration", ""))
        if seconds <= s.get("min_signal_seconds", 180):
            continue   # a Short: its views say nothing about demand for a long documentary
        views = int(v["statistics"].get("viewCount", 0))
        channel_subs = subs[v["snippet"]["channelId"]]
        ratio = views / max(channel_subs, 1000)
        if ratio >= s["outlier_ratio"]:
            pillar, kind = found[v["id"]]
            signals.append({
                "video_id": v["id"],
                "title": v["snippet"]["title"],
                "channel": v["snippet"]["channelTitle"],
                "views": views,
                "subscribers": channel_subs,
                "ratio": round(ratio, 2),
                "published": v["snippet"]["publishedAt"][:10],
                "age_days": (age := max(1, (now - datetime.fromisoformat(v["snippet"]["publishedAt"].replace("Z", "+00:00"))).days)),
                "views_per_day": round(views / age),
                "duration": v["contentDetails"]["duration"],
                "pillar": pillar or niche.classify(cfg.niche, v["snippet"]["title"]) or "",
                "signal_type": kind,
            })
    return sorted(signals, key=lambda x: x["ratio"], reverse=True)


def iso_seconds(duration: str) -> int:
    """Seconds in a YouTube ISO 8601 duration ("PT15M8S" -> 908); 0 if it can't be read."""
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", duration or "")
    if not m:
        return 0
    d, h, mi, se = (int(x or 0) for x in m.groups())
    return ((d * 24 + h) * 60 + mi) * 60 + se


def primary_pillar(cfg: Config, idea: IdeaProposal) -> tuple[str | None, str]:
    """Exactly one primary pillar: the planner's choice when it is a real pillar, else the tie-break rules on the
    central question. Returns (pillar, note); the note records a disagreement with the rules for you to see."""
    pillars = cfg.niche["pillars"]
    question = idea.central_question or idea.working_title
    rule = niche.classify(cfg.niche, question)
    if idea.pillar in pillars:
        note = "" if rule in (None, idea.pillar) else f"tie-break rules suggest {rule} for this question"
        return idea.pillar, note
    if rule:
        return rule, f"planner gave {idea.pillar!r}; classified by its central question"
    return None, f"no pillar for {idea.pillar!r}"


def propose(cfg: Config, db: DB, llm: LLM) -> list[int]:
    """Ideas grounded in the research signals, each with one primary pillar, checked against the editorial red
    lines and earlier videos, scored for topic selection (topics.py) and ordered best first, with a small,
    capped preference for pillars below their target share."""
    from . import topics
    signals = find_outliers(cfg)
    existing = [v["title"] for v in db.all()]
    n = cfg.settings["ideas"]["proposals_per_run"]
    nc = cfg.niche
    mix = niche.distribution(cfg, db)
    system = (
        f"You plan videos for the faceless YouTube channel '{nc['channel_name']}' ({nc['channel_handle']}): "
        f"{nc['tagline']}\n{niche.positioning_text(nc)}\nAudience: {niche.audience_text(nc)}\n"
        f"Tone: {niche.tone_text(nc)}\n{niche.editorial_text(nc)}"
    )
    disc = "\n".join(f"- {k}: {', '.join(v)}" for k, v in nc["discovery"].items() if k != "search_terms" and isinstance(v, list))
    prompt = (
        f"Propose {n} video ideas. Each must be grounded in one or more of the research signals below "
        "(recent videos that got far more views than their channel has subscribers); cite their video ids. "
        "Take a fresh, explanatory angle rather than copying the title. Don't pick a topic only because it is "
        "trending: every idea needs a real documentary story (a mystery, an investigation and a turning point) and "
        "credible research behind it.\n"
        "For each idea give the central_question it answers, the storytelling_opportunity, the discovery_signal it "
        "comes from (scientific, engineering, curiosity or emerging_technology), exactly one primary pillar chosen by "
        "the central question with pillar_reason, and any secondary_tags.\n\n"
        f"Look for:\n{disc}\n\n{niche.pillar_text(nc)}\n\n"
        "Recent published mix against the targets (favour pillars marked under, without lowering quality):\n"
        + json.dumps({p: {k: r[k] for k in ("target", "actual", "status")} for p, r in mix["pillars"].items()}, indent=1)
        + "\n\nResearch signals:\n" + json.dumps(signals[:40], indent=1)
        + "\n\nAlready made or planned (do not repeat):\n" + json.dumps(existing[-100:])
    )
    slate = llm.parse(system=system, prompt=prompt, schema=IdeaSlate,
                      effort=cfg.settings["llm"]["judge_effort"], fake=lambda: _fake_slate(signals, n))

    kept: list[tuple[IdeaProposal, str]] = []
    for idea in slate.ideas[:n]:
        pillar, note = primary_pillar(cfg, idea)
        if pillar is None or niche.red_lines(" ".join((idea.working_title, idea.premise, idea.central_question))):
            continue
        if topics.duplicate_of(idea.working_title, idea.central_question, existing + [k.working_title for k, _ in kept]):
            continue
        kept.append((idea.model_copy(update={"pillar": pillar,
                                             "secondary_tags": [t for t in idea.secondary_tags if t != pillar]}), note))
    evaluations = topics.evaluate(cfg, llm, [k for k, _ in kept], signals)
    scored = []
    for (idea, note), ev in zip(kept, evaluations):
        row = mix["pillars"][idea.pillar]
        gap = row["gap"] if row["status"] == "under" else 0.0
        channels = len({s["channel"] for s in signals if s["video_id"] in idea.signal_video_ids})
        score = topics.verdict(cfg, ev, idea, gap, channels) if ev else {
            "score": None, "rank_score": -1, "recommended": False, "flags": ["topic score unavailable: the evaluation failed"]}
        scored.append((idea, note, score))
    ratio_by_id = {s["video_id"]: s["ratio"] for s in signals}
    created = []
    for idea, note, score in sorted(scored, key=lambda x: x[2]["rank_score"], reverse=True):
        ratios = [ratio_by_id[i] for i in idea.signal_video_ids if i in ratio_by_id]
        created.append(db.create_video(
            Status.IDEA_PROPOSED,
            pillar=idea.pillar,
            title=idea.working_title,
            premise=idea.premise,
            idea=idea.model_dump() | {"signals": [s for s in signals if s["video_id"] in idea.signal_video_ids],
                                      "topic_score": score, "pillar_note": note},
            outlier_ratio=max(ratios) if ratios else None,
        ))
        existing.append(idea.working_title)
    return created


def _fake_signals() -> list[dict]:
    return [
        {"video_id": "fXmIIKqqxWw", "title": "The First Brain Was Just Uploaded To A Computer",
         "channel": "There's An AI For That", "views": 1832953, "subscribers": 68000, "ratio": 26.96,
         "published": "2026-10-08", "duration": "PT16M46S", "pillar": "science_breakthroughs"},
        {"video_id": "ujkD4SxPKOI", "title": "AI Just Crossed the Terrifying Line - Now What?",
         "channel": "Kurzgesagt", "views": 23050974, "subscribers": 25800000, "ratio": 0.89,
         "published": "2026-10-05", "duration": "PT21M44S", "pillar": "ai_and_future"},
        {"video_id": "eNkxTjirY-Q", "title": "The Sun Is Weirder Than You Think",
         "channel": "Cleo Abram", "views": 9759500, "subscribers": 8920000, "ratio": 1.09,
         "published": "2026-09-30", "duration": "PT18M14S", "pillar": "space_and_earth"},
    ]


def _fake_slate(signals: list[dict], n: int) -> IdeaSlate:
    stamp = datetime.now().strftime("%H%M%S")
    return IdeaSlate(ideas=[
        IdeaProposal(
            pillar=s["pillar"],
            working_title=f"[dry run {stamp}] What '{s['title']}' Really Means",
            premise=f"A calm explainer of the story behind '{s['title']}'.",
            why_it_will_perform=f"Source video reached {s['ratio']}x its channel's subscribers.",
            thumbnail_concept="One bold subject, three words of text",
            signal_video_ids=[s["video_id"]],
            central_question=f"What does '{s['title']}' really show?",
            storytelling_opportunity="Dry run: a claim, the investigation behind it, and what the evidence shows.",
            discovery_signal="scientific",
        )
        for s in signals[:n]
    ])

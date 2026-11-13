"""Stage 8: post-publish performance review (docs/VIRALITY_CHECKLIST.md sections 5-7): snapshots on the
checklist's schedule, a per-video performance report against the working targets, a lessons log, and the
digest that recalibrates the scorer. The pre-publish Virality Score is never changed by these results."""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median

from .. import quota
from ..config import ROOT, Config
from ..db import DB, UPLOADED, Status
from ..llm import LLM, labels
from ..schemas import Lessons

SNAPSHOTS = {"6h": 6, "24h": 24, "48h": 48, "7d": 168, "28d": 672}   # snapshot name -> hours after publish
LATE_AFTER_HOURS = 6   # a snapshot taken more than this after its age is measured up to its age, not up to now
METRICS = ("views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,subscribersGained,likes,"
           "comments,shares")
IMPRESSIONS = "videoThumbnailImpressions,videoThumbnailImpressionsClickRate"   # not offered to every channel
LESSONS = ROOT / "docs" / "LESSONS.md"   # the default; YTAUTO_LESSONS points elsewhere (tests use a temp file)


def lessons_file() -> Path:
    """The lessons log the writer reads and reviews append to."""
    return Path(os.environ.get("YTAUTO_LESSONS") or LESSONS)
# Working targets from the checklist (section 5): (initial, strong). Percentages; view duration is a share of length.
TARGETS = {"CTR": (4, 7), "First 30-second retention": (60, 70), "Average percentage viewed": (35, 50),
           "Like rate": (3, 5), "Share rate": (0.5, 1)}


def _query(api, video_id: str, start: str, end: str, metrics: str, dimensions: str | None = None) -> dict:
    kw = {"dimensions": dimensions} if dimensions else {}
    return api.reports().query(ids="channel==MINE", startDate=start, endDate=end, metrics=metrics,
                               filters=f"video=={video_id}", **kw).execute()


def fetch(api, video_id: str, published: datetime, now: datetime, yt=None) -> dict:
    """One snapshot: totals, impressions/CTR where available, and the retention curve once it exists.
    YouTube Analytics runs 1-2 days behind, so live view/like/comment counts come from the Data API (`yt`)."""
    start, end = published.date().isoformat(), now.date().isoformat()
    res = _query(api, video_id, start, end, METRICS)
    headers = [h["name"] for h in res.get("columnHeaders", [])]
    rows = res.get("rows") or []
    data = dict(zip(headers, rows[0])) if rows else {h: None for h in headers}   # no rows yet is "unknown", not zero
    data["analytics_ready"] = bool(rows and data.get("views"))
    if yt is not None:
        items = yt.videos().list(part="statistics", id=video_id).execute().get("items") or [{}]
        stats = items[0].get("statistics", {})
        for key, live in (("views", "viewCount"), ("likes", "likeCount"), ("comments", "commentCount")):
            data[key] = max(int(data.get(key) or 0), int(stats.get(live, 0)))
    try:
        res = _query(api, video_id, start, end, IMPRESSIONS)
        data.update(zip([h["name"] for h in res.get("columnHeaders", [])], (res.get("rows") or [[None, None]])[0]))
        data["impressions_source"] = "api"
    except Exception as e:   # not offered to this channel: record that, so CTR is "unavailable", never zero
        data["impressions_source"] = f"unavailable from the API ({type(e).__name__}); record it from Studio: python -m ytauto studio"
    try:
        res = _query(api, video_id, start, end, "views", "insightTrafficSourceType")
        data["traffic_sources"] = {r[0]: r[1] for r in res.get("rows") or []}
    except Exception:
        data["traffic_sources"] = None
    try:
        res = _query(api, video_id, start, end, "audienceWatchRatio,relativeRetentionPerformance", "elapsedVideoTimeRatio")
        rows = res.get("rows") or []
        data["retention"] = [[r[0], r[1]] for r in rows]   # [[share of video elapsed, share of viewers still watching]]
        data["relative_retention"] = [[r[0], r[2]] for r in rows]   # vs YouTube videos of similar length: 0.5 = median
    except Exception:
        data["retention"], data["relative_retention"] = [], []
    return data


def collect(cfg: Config, db: DB, llm: LLM | None = None) -> int:
    """Fetch every snapshot that is due and not yet stored, then refresh that video's performance review.
    Returns how many snapshots were saved."""
    if cfg.dry_run:
        return 0
    from ..youtube_auth import analytics, youtube

    api, yt, saved, now = None, None, 0, datetime.now(timezone.utc)
    blocked = quota.blocked_until()   # Data API out of quota: no publicity checks or live counts this run
    for v in db.by_status(*UPLOADED):
        if not v["youtube_id"] or not v["publish_at"]:
            continue
        published = datetime.fromisoformat(v["publish_at"].replace("Z", "+00:00"))
        have = db.metrics(v["id"])
        if v["status"] == Status.SCHEDULED:
            # Until YouTube shows it public (on schedule, or early/late by hand in Studio): one check a run, 1 quota
            # unit. A video that isn't public yet has nothing to measure, and a snapshot taken now would never be
            # retaken once it is.
            if blocked:
                continue
            yt = yt or youtube()
            if (public_at := actual_publish(db, v, yt)) is None:
                continue
            published = public_at
            db.set_status(v["id"], Status.PUBLISHED, f"public on YouTube since {public_at:%Y-%m-%d %H:%M} UTC")
        due = [n for n, hours in SNAPSHOTS.items() if n not in have and (now - published).total_seconds() >= hours * 3600]
        for name in due:
            api = api or analytics()
            if not blocked:
                yt = yt or youtube()
            # Collected late (the PC was off, runs paused): measure the window up to the snapshot's own age, so a
            # "24h" row never holds a week of data, and leave out today's live counts, which belong to now.
            at = published + timedelta(hours=SNAPSHOTS[name])
            late = (now - at).total_seconds() > LATE_AFTER_HOURS * 3600
            data = fetch(api, v["youtube_id"], published, at if late else now, None if late or blocked else yt)
            db.save_metrics(v["id"], name, data | {"collected_late": late, "window_end": at.isoformat(timespec="seconds")})
            saved += 1
        if due:
            with labels(video=v["id"], stage="analytics"):
                review(cfg, db, db.get(v["id"]), llm if due[-1] in ("7d", "28d") else None)
    return saved


def actual_publish(db: DB, v: dict, yt) -> datetime | None:
    """When YouTube made the video public, or None while it is still private. If that differs from the scheduled
    time by more than 5 minutes (made public by hand in Studio, early or late), it is saved as its publish_at so
    snapshots count from when it really went out."""
    items = yt.videos().list(part="status,snippet", id=v["youtube_id"]).execute().get("items") or []
    if not items or items[0].get("status", {}).get("privacyStatus") != "public":
        return None
    when = items[0]["snippet"]["publishedAt"]
    at = datetime.fromisoformat(when.replace("Z", "+00:00"))
    scheduled = datetime.fromisoformat(v["publish_at"].replace("Z", "+00:00")) if v.get("publish_at") else None
    if scheduled is None or abs((at - scheduled).total_seconds()) > 300:
        db.update(v["id"], publish_at=when)
        word = "" if scheduled is None else " early" if at < scheduled else " late"
        db.note(v["id"], f"made public{word}: publish time set to {when} (was scheduled for {v['publish_at']})")
    return at


# ---------------------------------------------------------------- funnel diagnosis

TRAFFIC_NAMES = {"SUBSCRIBER": "browse (home and subscription feeds)", "RELATED_VIDEO": "suggested videos",
                 "YT_SEARCH": "YouTube search", "EXT_URL": "external sites", "YT_CHANNEL": "channel page",
                 "NO_LINK_OTHER": "direct or unknown", "PLAYLIST": "playlists", "NOTIFICATION": "notifications",
                 "SHORTS": "Shorts feed", "END_SCREEN": "end screens"}
MIN_VIEWS = 100          # fewer views than this: retention shape is noise
MIN_IMPRESSIONS = 1000   # fewer impressions than this: CTR is noise
CTR_FLOOR = 4.0          # % on 1,000+ impressions: below this the packaging is worth working on (YouTube puts most
                         # channels between 2% and 10%; it varies with traffic source, so this flags, never proves)
MIN_HOURS = 48           # younger than this: YouTube is still testing the video
# The four above are defaults; settings.yaml `analytics` overrides them (diagnosis_limits).


def diagnosis_limits(cfg: Config) -> dict:
    a = cfg.settings.get("analytics") or {}
    return {"min_views": a.get("min_views", MIN_VIEWS), "min_impressions": a.get("min_impressions", MIN_IMPRESSIONS),
            "ctr_floor": a.get("ctr_floor", CTR_FLOOR), "min_hours": a.get("min_hours", MIN_HOURS)}


def _at(curve: list, ratio: float) -> float | None:
    return min(curve, key=lambda r: abs(r[0] - ratio))[1] if curve else None


def diagnose(v: dict, m: dict | None, studio: dict | None = None, now: datetime | None = None,
             limits: dict | None = None) -> dict:
    """Where in the funnel this video is losing people, with the evidence and how sure we can be. Uses only measured
    numbers; anything missing is reported as missing, and small samples are named as such instead of concluded on."""
    now = now or datetime.now(timezone.utc)
    lim = {"min_views": MIN_VIEWS, "min_impressions": MIN_IMPRESSIONS, "ctr_floor": CTR_FLOOR,
           "min_hours": MIN_HOURS} | (limits or {})
    out = {"stages": [], "evidence": [], "unknown": [], "confidence": "low"}
    if not m:
        out["unknown"].append("no analytics snapshot yet")
        return out
    published = datetime.fromisoformat(v["publish_at"].replace("Z", "+00:00")) if v.get("publish_at") else None
    hours = (now - published).total_seconds() / 3600 if published else None
    views = m.get("views")
    if hours is not None and hours < lim["min_hours"]:
        out["unknown"].append(f"only {hours:.0f} hours old: YouTube is still testing it; nothing can be concluded yet")
        return out
    imp = (studio or {}).get("impressions") or m.get("videoThumbnailImpressions")
    ctr = (studio or {}).get("ctr") if (studio or {}).get("ctr") is not None else m.get("videoThumbnailImpressionsClickRate")
    if imp is None:
        out["unknown"].append("impressions and CTR: not available from the API for this channel; read them in YouTube Studio "
                              "(Analytics > Reach) and record them with: python -m ytauto studio " + str(v["id"]))
    elif imp < lim["min_impressions"]:
        out["stages"].append("A. distribution")
        out["evidence"].append(f"only {imp:,} impressions: YouTube showed it to very few people, so CTR ({ctr}%) is too small a sample to judge")
    elif ctr is not None:
        out["evidence"].append(f"{imp:,} impressions at {ctr:.1f}% CTR")
        if ctr < lim["ctr_floor"]:
            out["stages"].append("B. packaging")
            out["evidence"].append(f"CTR {ctr:.1f}% is under {lim['ctr_floor']:g}% on enough impressions to count: the title and "
                                   "thumbnail aren't earning the click often enough")
    src = m.get("traffic_sources") or {}
    total = sum(src.values()) or 0
    if total:
        share = {k: x / total for k, x in src.items()}
        search = share.get("YT_SEARCH", 0)
        out["evidence"].append("traffic: " + ", ".join(f"{TRAFFIC_NAMES.get(k, k.lower())} {x:.0%}"
                                                     for k, x in sorted(share.items(), key=lambda kv: -kv[1])))
        if search < 0.1:
            out["stages"].append("A. distribution")
            out["evidence"].append(f"search brings {search:.0%} of views: the title and topic aren't matching what people search for")
    rel = m.get("relative_retention") or []
    if views is not None and views < lim["min_views"]:
        out["unknown"].append(f"retention from only {views} views: too few to trust the curve's shape")
    if rel:
        early, mid = _at(rel, 0.1), _at(rel, 0.5)
        if early is not None and early < 0.4:
            out["stages"].append("C. opening")
            out["evidence"].append(f"at 10% of the video, retention is better than only {early:.0%} of similar-length YouTube videos")
        if mid is not None and mid < 0.3:
            out["stages"].append("D. storytelling")
            out["evidence"].append(f"by the midpoint, better than only {mid:.0%} of similar-length videos")
    if m.get("averageViewPercentage") is not None:
        out["evidence"].append(f"average viewed {m['averageViewPercentage']:.0f}%")
    out["stages"] = list(dict.fromkeys(out["stages"]))
    out["confidence"] = "medium" if (views or 0) >= lim["min_views"] and imp and imp >= lim["min_impressions"] else "low"
    return out


def _first_30s(retention: list, seconds: float) -> float | None:
    """Share of viewers still watching at 0:30, from the retention curve."""
    if not retention or not seconds:
        return None
    at = min(30 / seconds, 1.0)
    return 100 * min(retention, key=lambda r: abs(r[0] - at))[1]


def _drops(retention: list, timings: dict, lines: list[str], n: int = 3) -> list[str]:
    """The steepest falls in the retention curve, with the narration playing at that moment."""
    falls = sorted(((retention[i][1] - retention[i + 1][1], retention[i][0]) for i in range(len(retention) - 1)), reverse=True)[:n]
    out = []
    for fall, ratio in falls:
        t = ratio * timings["duration"]
        line = next((l for l in reversed(timings["lines"]) if l["start"] <= t), None)
        text = lines[line["index"]] if line and line["index"] < len(lines) else ""
        out.append(f"{int(t) // 60}:{int(t) % 60:02d}: -{fall * 100:.1f} pts, during \"{text[:90]}\"")
    return out


def performance_patterns(cfg: Config, db: DB) -> list[dict]:
    """One row per published video with real data: how it opened and was built (hook line, sections, the judge's
    criterion scores) beside what viewers did (impressions, CTR, view duration, % viewed, first-30-second retention,
    subscribers, traffic sources when collected). Measured results, never predictions; text alone can't predict views."""
    from ..schemas import Script
    rows = []
    for v in db.by_status(*UPLOADED):
        snaps = db.metrics(v["id"])
        name = next((k for k in reversed(list(SNAPSHOTS)) if k in snaps), None)
        m = snaps.get(name) if name else None
        if not m or not m.get("analytics_ready", True):
            continue
        script = Script.model_validate(v["script"]) if v.get("script") else None
        lines = [l.narration for l in script.lines()] if script else []
        seconds = (v.get("timings") or {}).get("duration") or 0
        # The API doesn't give this channel impressions or CTR; the Studio numbers you record are the real ones
        # (the same preference as `diagnose`).
        studio = (v.get("metadata") or {}).get("studio") or {}
        rows.append({
            "id": v["id"], "title": v["title"], "snapshot": name, "hook": lines[0] if lines else "",
            "sections": [s.heading for s in script.sections] if script else [],
            "criteria": {s["criterion"]: s["score"] for s in (v.get("score_card") or {}).get("scores", [])},
            "impressions": studio.get("impressions") or m.get("videoThumbnailImpressions"),
            "ctr": studio["ctr"] if studio.get("ctr") is not None else m.get("videoThumbnailImpressionsClickRate"),
            "views": m.get("views", 0), "average_view_duration": m.get("averageViewDuration"),
            "average_percentage_viewed": m.get("averageViewPercentage"),
            "first_30s": _first_30s(m.get("retention") or [], seconds),
            "subscribers": m.get("subscribersGained"), "traffic_sources": m.get("traffic_sources"),   # not collected yet
            "drops": _drops(m["retention"], v["timings"], lines, 2) if m.get("retention") and v.get("timings") and lines else [],
            "thumbnail_approach": _thumb_approach(v.get("metadata") or {}),
            "title_strategy": _title_strategy(v),
        })
    return rows


def _title_strategy(v: dict) -> str | None:
    """The title plan's strategy for the uploaded title (curiosity, mystery, ...), when it came from the plan."""
    meta = v.get("metadata") or {}
    titles, k = meta.get("titles") or [], meta.get("chosen_title", 0)
    title = titles[k] if isinstance(k, int) and 0 <= k < len(titles) else v.get("title")
    return (meta.get("title_strategies") or {}).get(title)


def _thumb_approach(meta: dict) -> str | None:
    """Which planned thumbnail concept was uploaded (mystery, scale, ...), so results can be compared by approach."""
    concepts, k = meta.get("thumbnail_concepts") or [], meta.get("chosen_thumbnail", 0)
    return concepts[k]["approach"] if isinstance(k, int) and 0 <= k < len(concepts) else None


def lessons_for_writer(cfg: Config, db: DB) -> str:
    """Real results of published videos for the brief and the writer, labelled as measured, never mixed with
    predictions. Empty until there is data."""
    rows = []
    for p in performance_patterns(cfg, db):
        rows.append(f"- {p['title']}: {p['views']} views, {p['average_percentage_viewed'] or 0:.0f}% watched on average"
                    + (f", CTR {p['ctr']:.1f}% on {p['impressions']:,} impressions" if p["ctr"] is not None and p["impressions"] else "")
                    + (f", {p['first_30s']:.0f}% still watching at 30 s" if p["first_30s"] is not None else "")
                    + (f", {p['subscribers']} subscribers gained" if p["subscribers"] else "")
                    + (f", {p['thumbnail_approach']} thumbnail" if p.get("thumbnail_approach") else "")
                    + (f", {p['title_strategy']} title" if p.get("title_strategy") else "")
                    + (f"; opened with: \"{p['hook'][:120]}\"" if p["hook"] else "")
                    + (f"; steepest drop-offs: {'; '.join(p['drops'])}" if p["drops"] else ""))
    lessons = lessons_for_prompt(cfg, db)
    if not rows and not lessons:
        return ""
    return ("MEASURED on YouTube (real viewers, small samples; these are results, not predictions):\n" + "\n".join(rows)
            + (f"\nLessons logged so far:\n{lessons}" if lessons else ""))


LESSON_HEADING = re.compile(r"^## #(\d+)\b", re.M)


def _latest_views(db: DB, video_id: int) -> int:
    snaps = db.metrics(video_id)
    latest = next((snaps[n] for n in reversed(list(SNAPSHOTS)) if n in snaps), {})
    return int(latest.get("views") or 0)


def lessons_for_prompt(cfg: Config, db: DB) -> str:
    """The lessons the writer and the brief see (AUD-16): whole entries only, newest first, at most
    analytics.lessons_entries of them within analytics.lessons_chars (the newest always goes in whole), and only
    from videos with at least analytics.min_views views, so a lesson drawn from a handful of viewers never steers
    the writer. Every entry stays in docs/LESSONS.md for you to read."""
    log = lessons_file()
    if not log.exists():
        return ""
    a = cfg.settings.get("analytics") or {}
    budget, most = int(a.get("lessons_chars", 2000)), int(a.get("lessons_entries", 10))
    min_views = diagnosis_limits(cfg)["min_views"]
    text = log.read_text(encoding="utf-8")
    starts = [m.start() for m in LESSON_HEADING.finditer(text)]
    entries = [text[s:e].strip() for s, e in zip(starts, starts[1:] + [len(text)])]
    kept, size = [], 0
    for entry in reversed(entries):   # appended in time order, so the newest is last
        if len(kept) >= most:
            break
        if _latest_views(db, int(LESSON_HEADING.match(entry)[1])) < min_views:
            continue
        if kept and size + len(entry) > budget:
            break
        kept.append(entry)
        size += len(entry)
    return "\n\n".join(reversed(kept))


def review(cfg: Config, db: DB, v: dict, llm: LLM | None = None) -> Path:
    """media/<id>/performance.md: each snapshot against the checklist's working targets, the retention drop-offs,
    and the pre-publish prediction beside the results. With an LLM (7d, 28d), adds lessons to docs/LESSONS.md."""
    from ..schemas import Script
    snaps = db.metrics(v["id"])
    seconds = (v.get("timings") or {}).get("duration") or 0
    lines = [l.narration for l in Script.model_validate(v["script"]).lines()] if v.get("script") else []
    meta = v.get("metadata") or {}
    pre = meta.get("virality")
    out = [f"# Performance review: #{v['id']} {v['title']}", "",
           f"YouTube ID {v['youtube_id']}, published {v['publish_at']}. Targets are the checklist's working "
           "benchmarks for planning, not YouTube thresholds; compare with the channel's own videos as it grows.", ""]
    rows = []
    for name in SNAPSHOTS:
        m = snaps.get(name)
        if not m:
            continue
        views = m.get("views") or 0
        actual = {"CTR": m.get("videoThumbnailImpressionsClickRate") if m.get("videoThumbnailImpressionsClickRate") is not None
                  else (meta.get("studio") or {}).get("ctr"),
                  "First 30-second retention": _first_30s(m.get("retention") or [], seconds),
                  "Average percentage viewed": m.get("averageViewPercentage"),
                  "Like rate": 100 * (m.get("likes") or 0) / views if views else None,
                  "Share rate": 100 * (m.get("shares") or 0) / views if views else None}
        rows.append((name, m, actual))
    if not rows:
        out.append("No snapshots yet: the first is taken 6 hours after publishing.")
    for name, m, actual in rows:
        out += [f"## {name}", "", f"{m.get('views') or 0:,} views, {m.get('estimatedMinutesWatched') or 0:,} minutes watched, "
                f"average view {int(m.get('averageViewDuration') or 0) // 60}:{int(m.get('averageViewDuration') or 0) % 60:02d}, "
                f"{m.get('subscribersGained', 0)} subscribers, {m.get('shares', 0)} shares, {m.get('comments', 0)} comments"
                + (f", {m.get('videoThumbnailImpressions'):,} impressions" if m.get("videoThumbnailImpressions") else ""), "",
                *([] if m.get("analytics_ready", True) else
                  ["YouTube Analytics hadn't processed this period yet (it runs 1-2 days behind): views, likes and "
                   "comments are live counts; watch time, retention and shares appear in later snapshots.", ""]),
                "| Metric | Actual | Initial target | Strong target |", "|---|---|---|---|"]
        for metric, (lo, hi) in TARGETS.items():
            a = actual[metric]
            mark = "" if a is None else " ✅" if a >= hi else " 🆗" if a >= lo else " ⚠️"
            out.append(f"| {metric} | {'see YouTube Studio' if a is None and metric == 'CTR' else 'not yet' if a is None else f'{a:.1f}%'}{mark} | {lo}% | {hi}% |")
        if seconds:
            out.append(f"| Average view duration | {int(m.get('averageViewDuration') or 0) // 60}:{int(m.get('averageViewDuration') or 0) % 60:02d} | "
                       f"{int(seconds * .35) // 60}:{int(seconds * .35) % 60:02d} (35%) | {int(seconds * .5) // 60}:{int(seconds * .5) % 60:02d} (50%) |")
        if m.get("retention") and v.get("timings"):
            out += ["", "Steepest drop-offs:"] + [f"- {d}" for d in _drops(m["retention"], v["timings"], lines)]
        out.append("")
    if rows:
        dx = diagnose(v, rows[-1][1], meta.get("studio"), limits=diagnosis_limits(cfg))
        out += ["## Where it loses people (funnel diagnosis)", "",
                f"Stages to look at: {', '.join(dx['stages']) or 'none clearly'} (confidence: {dx['confidence']})", ""]
        out += [f"- {e}" for e in dx["evidence"]] + [f"- Unknown: {u}" for u in dx["unknown"]] + [""]
    if pre:
        out += ["## Prediction vs result", "", f"Pre-publish Virality Score: {pre['score']:.0f}/100 ({pre['band']}); "
                "it is not changed by these results.", ""] + [f"- {c['cat']}. {c['name']}: {c['points']:g}/{c['max']}" for c in pre["categories"]]
    path = cfg.video_dir(v["id"]) / "performance.md"
    path.write_text("\n".join(out) + "\n", encoding="utf-8")

    views = int((rows[-1][1].get("views") or 0) if rows else 0)
    if llm and rows and views < diagnosis_limits(cfg)["min_views"]:   # too few viewers to learn from (AUD-16)
        with path.open("a", encoding="utf-8") as f:
            f.write(f"\nNo lessons written: {views} views is under analytics.min_views "
                    f"({diagnosis_limits(cfg)['min_views']}); a pattern from this few viewers would be noise.\n")
    elif llm and rows:
        result = llm.parse(system="You review YouTube performance for an evidence-based science channel.",
                           prompt=("From this performance review, write 2-5 specific lessons for future videos (scripts, "
                                   "hooks, narration, editing, thumbnails): what to repeat and what to change. Only "
                                   "lessons the data supports; say when the sample is too small.\n\n" + "\n".join(out)),
                           schema=Lessons, effort=cfg.settings["llm"]["judge_effort"], fake=lambda: Lessons(lessons=[]))
        if result.lessons:
            log = lessons_file()
            if not log.exists():
                log.write_text("# Lessons log\n\nOne entry per video review (checklist section 7). Update the "
                                   "scoring rubric only when several entries agree.\n", encoding="utf-8")
            with log.open("a", encoding="utf-8") as f:
                f.write(f"\n## #{v['id']} {v['title']} ({rows[-1][0]}, {datetime.now(timezone.utc).date()})\n\n"
                        + "\n".join(f"- {l}" for l in result.lessons) + "\n")
    return path


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sx = sum((x - mx) ** 2 for x in xs) ** 0.5
    sy = sum((y - my) ** 2 for y in ys) ** 0.5
    if not sx or not sy:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy)


def report(cfg: Config, db: DB, snapshot: str = "7d") -> str:
    """Plain-text digest: performance vs channel median, per pillar, and which rubric criteria predict retention."""
    rows = []
    for v in db.by_status(*UPLOADED):
        m = db.metrics(v["id"]).get(snapshot)
        if m:
            rows.append((v, m))
    if not rows:
        return f"No {snapshot} snapshots yet."
    med = median(m.get("views") or 0 for _, m in rows) or 1
    lines = [f"{len(rows)} videos with {snapshot} data. Median views: {med:,.0f}", ""]
    for v, m in sorted(rows, key=lambda r: r[1].get("views") or 0, reverse=True):
        lines.append(f"{(m['views'] or 0) / med:>5.1f}x  {m['views'] or 0:>9,}  {m.get('averageViewPercentage') or 0:>5.1f}%  "
                     f"score {v['script_score'] or 0:>5.1f}  [{v['pillar']}] {v['title']}")
    from .. import niche
    mix = niche.distribution(cfg, db)
    lines += ["", f"Pillar mix of the last {mix['published']} published videos (window {mix['window']}; targets never "
              "change automatically):"]
    lines += [f"  {p}: {r['count']} ({r['actual']:.0%} vs target {r['target']:.0%}) {r['status']}" for p, r in mix["pillars"].items()]
    lines += ["", "By pillar (median views):"]
    for pillar in cfg.niche["pillars"]:
        views = [m["views"] for v, m in rows if v["pillar"] == pillar and m.get("views") is not None]
        if views:
            lines.append(f"  {pillar}: {median(views):,.0f} over {len(views)} videos")
    lines += ["", "Does each rubric criterion predict average view percentage? (Pearson r; needs 10+ videos to trust)"]
    for criterion in cfg.rubric["criteria"]:
        # A snapshot YouTube hadn't processed yet has no watch percentage: it is left out, never counted as 0.
        pairs = [(s["score"], m["averageViewPercentage"]) for v, m in rows if m.get("averageViewPercentage") is not None
                 for s in (v["score_card"] or {}).get("scores", []) if s["criterion"] == criterion]
        r = _pearson([p[0] for p in pairs], [p[1] for p in pairs])
        lines.append(f"  {criterion}: {'n/a' if r is None else f'{r:+.2f}'}")
    return "\n".join(lines)

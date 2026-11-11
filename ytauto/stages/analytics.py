"""Stage 8: post-publish performance review (docs/VIRALITY_CHECKLIST.md sections 5-7): snapshots on the
checklist's schedule, a per-video performance report against the working targets, a lessons log, and the
digest that recalibrates the scorer. The pre-publish Virality Score is never changed by these results."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from statistics import median

from ..config import ROOT, Config
from ..db import DB, Status
from ..llm import LLM
from ..schemas import Lessons

SNAPSHOTS = {"6h": 6, "24h": 24, "48h": 48, "7d": 168, "28d": 672}   # snapshot name -> hours after publish
METRICS = ("views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,subscribersGained,likes,"
           "comments,shares")
IMPRESSIONS = "videoThumbnailImpressions,videoThumbnailImpressionsClickRate"   # not offered to every channel
LESSONS = ROOT / "docs" / "LESSONS.md"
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
    data = dict(zip(headers, (res.get("rows") or [[0] * len(headers)])[0]))
    data["analytics_ready"] = bool(data.get("views"))
    if yt is not None:
        items = yt.videos().list(part="statistics", id=video_id).execute().get("items") or [{}]
        stats = items[0].get("statistics", {})
        for key, live in (("views", "viewCount"), ("likes", "likeCount"), ("comments", "commentCount")):
            data[key] = max(int(data.get(key) or 0), int(stats.get(live, 0)))
    try:
        res = _query(api, video_id, start, end, IMPRESSIONS)
        data.update(zip([h["name"] for h in res.get("columnHeaders", [])], (res.get("rows") or [[None, None]])[0]))
    except Exception:   # not available for this channel: CTR stays a YouTube Studio number
        pass
    try:
        res = _query(api, video_id, start, end, "audienceWatchRatio", "elapsedVideoTimeRatio")
        data["retention"] = res.get("rows") or []   # [[share of video elapsed, share of viewers still watching]]
    except Exception:
        data["retention"] = []
    return data


def collect(cfg: Config, db: DB, llm: LLM | None = None) -> int:
    """Fetch every snapshot that is due and not yet stored, then refresh that video's performance review.
    Returns how many snapshots were saved."""
    if cfg.dry_run:
        return 0
    from ..youtube_auth import analytics, youtube

    api, yt, saved, now = None, None, 0, datetime.now(timezone.utc)
    for v in db.by_status(Status.SCHEDULED):
        if not v["youtube_id"] or not v["publish_at"]:
            continue
        published = datetime.fromisoformat(v["publish_at"].replace("Z", "+00:00"))
        if published > now:   # scheduled for later, but it may have been made public by hand (1 quota unit)
            yt = yt or youtube()
            published = actual_publish(db, v, yt) or published
        have = db.metrics(v["id"])
        due = [n for n, hours in SNAPSHOTS.items() if n not in have and (now - published).total_seconds() >= hours * 3600]
        for name in due:
            api, yt = api or analytics(), yt or youtube()
            db.save_metrics(v["id"], name, fetch(api, v["youtube_id"], published, now, yt))
            saved += 1
        if due:
            review(cfg, db, db.get(v["id"]), llm if due[-1] in ("7d", "28d") else None)
    return saved


def actual_publish(db: DB, v: dict, yt) -> datetime | None:
    """When a scheduled video was in fact made public early (in YouTube Studio), that time, saved as its publish_at
    so snapshots count from it. None while it is still private."""
    items = yt.videos().list(part="status,snippet", id=v["youtube_id"]).execute().get("items") or []
    if not items or items[0].get("status", {}).get("privacyStatus") != "public":
        return None
    when = items[0]["snippet"]["publishedAt"]
    db.update(v["id"], publish_at=when)
    db.note(v["id"], f"made public early: publish time set to {when} (was scheduled for {v['publish_at']})")
    return datetime.fromisoformat(when.replace("Z", "+00:00"))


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
    for v in db.by_status(Status.SCHEDULED):
        snaps = db.metrics(v["id"])
        name = next((k for k in reversed(list(SNAPSHOTS)) if k in snaps), None)
        m = snaps.get(name) if name else None
        if not m or not m.get("analytics_ready", True):
            continue
        script = Script.model_validate(v["script"]) if v.get("script") else None
        lines = [l.narration for l in script.lines()] if script else []
        seconds = (v.get("timings") or {}).get("duration") or 0
        rows.append({
            "id": v["id"], "title": v["title"], "snapshot": name, "hook": lines[0] if lines else "",
            "sections": [s.heading for s in script.sections] if script else [],
            "criteria": {s["criterion"]: s["score"] for s in (v.get("score_card") or {}).get("scores", [])},
            "impressions": m.get("videoThumbnailImpressions"), "ctr": m.get("videoThumbnailImpressionsClickRate"),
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
    lessons = LESSONS.read_text(encoding="utf-8")[-2000:] if LESSONS.exists() else ""
    if not rows and not lessons:
        return ""
    return ("MEASURED on YouTube (real viewers, small samples; these are results, not predictions):\n" + "\n".join(rows)
            + (f"\nLessons logged so far:\n{lessons}" if lessons else ""))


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
        actual = {"CTR": m.get("videoThumbnailImpressionsClickRate"),
                  "First 30-second retention": _first_30s(m.get("retention") or [], seconds),
                  "Average percentage viewed": m.get("averageViewPercentage"),
                  "Like rate": 100 * m.get("likes", 0) / views if views else None,
                  "Share rate": 100 * m.get("shares", 0) / views if views else None}
        rows.append((name, m, actual))
    if not rows:
        out.append("No snapshots yet: the first is taken 6 hours after publishing.")
    for name, m, actual in rows:
        out += [f"## {name}", "", f"{m.get('views', 0):,} views, {m.get('estimatedMinutesWatched', 0):,} minutes watched, "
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
    if pre:
        out += ["## Prediction vs result", "", f"Pre-publish Virality Score: {pre['score']:.0f}/100 ({pre['band']}); "
                "it is not changed by these results.", ""] + [f"- {c['cat']}. {c['name']}: {c['points']:g}/{c['max']}" for c in pre["categories"]]
    path = cfg.video_dir(v["id"]) / "performance.md"
    path.write_text("\n".join(out) + "\n", encoding="utf-8")

    if llm and rows:
        result = llm.parse(system="You review YouTube performance for an evidence-based science channel.",
                           prompt=("From this performance review, write 2-5 specific lessons for future videos (scripts, "
                                   "hooks, narration, editing, thumbnails): what to repeat and what to change. Only "
                                   "lessons the data supports; say when the sample is too small.\n\n" + "\n".join(out)),
                           schema=Lessons, effort=cfg.settings["llm"]["judge_effort"], fake=lambda: Lessons(lessons=[]))
        if result.lessons:
            if not LESSONS.exists():
                LESSONS.write_text("# Lessons log\n\nOne entry per video review (checklist section 7). Update the "
                                   "scoring rubric only when several entries agree.\n", encoding="utf-8")
            with LESSONS.open("a", encoding="utf-8") as f:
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
    for v in db.by_status(Status.SCHEDULED):
        m = db.metrics(v["id"]).get(snapshot)
        if m:
            rows.append((v, m))
    if not rows:
        return f"No {snapshot} snapshots yet."
    med = median(m["views"] for _, m in rows) or 1
    lines = [f"{len(rows)} videos with {snapshot} data. Median views: {med:,.0f}", ""]
    for v, m in sorted(rows, key=lambda r: r[1]["views"], reverse=True):
        lines.append(f"{m['views'] / med:>5.1f}x  {m['views']:>9,}  {m['averageViewPercentage']:>5.1f}%  "
                     f"score {v['script_score'] or 0:>5.1f}  [{v['pillar']}] {v['title']}")
    from .. import niche
    mix = niche.distribution(cfg, db)
    lines += ["", f"Pillar mix of the last {mix['published']} published videos (window {mix['window']}; targets never "
              "change automatically):"]
    lines += [f"  {p}: {r['count']} ({r['actual']:.0%} vs target {r['target']:.0%}) {r['status']}" for p, r in mix["pillars"].items()]
    lines += ["", "By pillar (median views):"]
    for pillar in cfg.niche["pillars"]:
        views = [m["views"] for v, m in rows if v["pillar"] == pillar]
        if views:
            lines.append(f"  {pillar}: {median(views):,.0f} over {len(views)} videos")
    lines += ["", "Does each rubric criterion predict average view percentage? (Pearson r; needs 10+ videos to trust)"]
    for criterion in cfg.rubric["criteria"]:
        pairs = [(s["score"], m["averageViewPercentage"]) for v, m in rows
                 for s in (v["score_card"] or {}).get("scores", []) if s["criterion"] == criterion]
        r = _pearson([p[0] for p in pairs], [p[1] for p in pairs])
        lines.append(f"  {criterion}: {'n/a' if r is None else f'{r:+.2f}'}")
    return "\n".join(lines)

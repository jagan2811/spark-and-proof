"""CLI: python -m ytauto <command>"""
from __future__ import annotations

import argparse
import contextlib
import json
import sys

from . import approvals, pipeline, quota
from .config import get_config
from .db import DB, UPLOADED, WAITING, Status
from .llm import LLM
from .llm import labels as llm_labels
from .stages import analytics, ideas


def main() -> None:
    # Windows consoles default to cp1252; titles and scripts can contain any Unicode (e.g. "μs").
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(prog="ytauto", description="Faceless tech-explainer pipeline")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ideas", help="research outliers and propose ideas (checkpoint 1)")
    sub.add_parser("run", help="advance every video one stage (schedule this)")
    sub.add_parser("status", help="list videos by status")
    show = sub.add_parser("show", help="print one video's script, scores and QA")
    show.add_argument("id", type=int)
    ap = sub.add_parser("approve", help="approve the current checkpoint")
    ap.add_argument("id", type=int)
    ap.add_argument("--title", type=int, help="title option to use (1-based), at final review")
    ap.add_argument("--thumb", type=int, help="thumbnail option to use (1-based), at final review")
    ap.add_argument("--accept-unsourced", action="store_true", help="approve a brief whose claims lack a URL or DOI")
    ap.add_argument("--accept-unevaluated", action="store_true", help="approve a script whose evaluation failed")
    rj = sub.add_parser("reject", help="reject a video")
    rj.add_argument("id", type=int)
    rj.add_argument("--note", default="")
    im = sub.add_parser("improve", help="more section rewrites on a video's current script (never renders)")
    im.add_argument("id", type=int)
    im.add_argument("--rounds", type=int, default=3)
    im.add_argument("--patience", type=int, default=2, help="rejected rewrites in a row before stopping")
    im.add_argument("--force", action="store_true", help="go past scoring.max_total_rewrites for this video")
    rb = sub.add_parser("rebrief", help="plan a video's brief again around the story you choose (research is reused)")
    rb.add_argument("id", type=int)
    rb.add_argument("--story", required=True, help='the story concept, e.g. "The Evidence Court: each theory on trial"')
    rs = sub.add_parser("research", help="(re)do a video's web research; the fact check uses it from then on")
    rs.add_argument("id", type=int)
    tl = sub.add_parser("title", help="lock a video's title (kept through rewrites; first title option)")
    tl.add_argument("id", type=int)
    tl.add_argument("title")
    rt = sub.add_parser("retry", help="re-render a QA_FAILED video")
    rt.add_argument("id", type=int)
    rp = sub.add_parser("report", help="performance digest and rubric calibration")
    rp.add_argument("--snapshot", default="7d", choices=list(analytics.SNAPSHOTS))
    vs = sub.add_parser("virality", help="pre-publish Virality Score of a rendered video (docs/VIRALITY_CHECKLIST.md)")
    vs.add_argument("id", type=int)
    st_ = sub.add_parser("studio", help="record a video's impressions and CTR from YouTube Studio (the API doesn't give them)")
    st_.add_argument("id", type=int)
    st_.add_argument("--impressions", type=int, required=True)
    st_.add_argument("--ctr", type=float, required=True, help="impressions click-through rate in percent, e.g. 3.4")
    cr = sub.add_parser("credits", help="Google Flow credit ledger for a video (budget 800)")
    cr.add_argument("id", type=int)
    cr.add_argument("--line", type=int, help="record a generation for this script line")
    cr.add_argument("--credits", type=int, help="credits Flow charged for it")
    cr.add_argument("--outcome", default="ok", choices=["ok", "failed", "rejected"])
    cr.add_argument("--note", default="")
    pc = sub.add_parser("prompts", help="check hand-written Flow prompts against the script before making the clips")
    pc.add_argument("id", type=int)
    pc.add_argument("--file", required=True, help="prompt file: '## Line 01' (counted from 1) or '## line_000.mp4' headings")
    sub.add_parser("playlists", help="add videos already on YouTube to their pillar's playlist (upload.playlists)")
    sub.add_parser("diagnose", help="funnel diagnosis of every published video from its latest analytics")
    cl = sub.add_parser("calls", help="Claude calls from llm_times.jsonl by video and stage: count, minutes, cost")
    cl.add_argument("--video", type=int, help="only this video")
    pf = sub.add_parser("performance", help="post-publish performance review of an uploaded video")
    pf.add_argument("id", type=int)
    sub.add_parser("auth-youtube", help="one-time OAuth login for upload and analytics")
    args = p.parse_args()

    cfg = get_config()
    db = DB(cfg.db_path)
    if cfg.dry_run:
        print("[DRY_RUN] no paid API calls; placeholder voice and visuals; no upload")

    # A command that changes a video refuses while `run` works (it holds db/run.lock): both rewrite the same row's
    # JSON whole, so the later write would silently drop the other's keys (approval, scores, Studio numbers).
    # Read-only commands never take the lock.
    with contextlib.ExitStack() as stack:
        if args.cmd in WRITES and not stack.enter_context(pipeline.single_run(cfg.db_path.parent / "run.lock")):
            raise SystemExit(f"`{args.cmd}` waits for the `ytauto run` that is working now (db/run.lock is held); "
                             "nothing was changed. Run it again once that run has finished.")
        with llm_labels(video=getattr(args, "id", None), stage=args.cmd):   # call-log labels for CLI commands
            _dispatch(args, cfg, db)


# Commands that write to a video's row or files (they wait for a running `run`).
WRITES = {"approve", "reject", "improve", "rebrief", "research", "title", "retry", "virality", "studio",
          "performance", "credits", "prompts", "playlists"}


def _dispatch(args: argparse.Namespace, cfg, db: DB) -> None:
    if args.cmd == "ideas":
        try:
            ids = ideas.propose(cfg, db, LLM(cfg))
        except quota.QuotaExhausted as e:   # a message, not a traceback: nothing was created
            raise SystemExit(str(e))
        for i in ids:
            v = db.get(i)
            t = (v["idea"] or {}).get("topic_score") or {}
            score = f"topic {t['score']}/100" if t.get("score") is not None else "topic not scored"
            flags = ("; " + "; ".join(t["flags"])) if t.get("flags") else ""
            if problem := approvals.try_notify(v, f"Idea #{i} [{v['pillar']}] {score}{flags}\n{v['title']}\n{v['premise']}\n"
                                                  f"Question: {(v['idea'] or {}).get('central_question', '')}"):
                print(problem)
            print(f"#{i} [{v['pillar']}] {score}{flags}  {v['title']}")
        print(f"{len(ids)} idea(s) proposed. Approve with: python -m ytauto approve <id>")
    elif args.cmd == "run":
        with pipeline.single_run(cfg.db_path.parent / "run.lock") as free:
            if not free:
                raise SystemExit("Another `ytauto run` is still working (db/run.lock is held). Nothing was started.")
            pipeline.run_once(cfg, db, LLM(cfg))
    elif args.cmd == "status":
        for v in db.all():
            score = f"{v['script_score']:.1f}" if v["script_score"] is not None else "  -  "
            print(f"#{v['id']:<4} {v['status']:<19} {score:>5}  [{v['pillar']}] {v['title']}")
            if todo := WAITING.get(v["status"]):
                print(f"      waiting for you: {todo}")
    elif args.cmd == "show":
        if not (v := db.get(args.id)):
            raise SystemExit(f"No video {args.id}")
        print(json.dumps({k: v[k] for k in ("id", "status", "title", "premise", "script_score", "score_card", "script", "qa", "metadata")},
                         indent=2, ensure_ascii=False))
        for e in db.events(args.id):
            print(f"{e['at']}  {e['from_status']} -> {e['to_status']}  {e['note']}")
    elif args.cmd == "approve":
        v = db.get(args.id)
        if v and v["status"] == Status.READY_FOR_REVIEW and (args.title or args.thumb):
            meta = v["metadata"]
            for flag, key, options in ((args.title, "chosen_title", "titles"), (args.thumb, "chosen_thumbnail", "thumbnails")):
                if flag and not 1 <= flag <= len(meta.get(options) or []):
                    raise SystemExit(f"--{'title' if key == 'chosen_title' else 'thumb'} {flag}: choose 1-{len(meta.get(options) or [])}")
                if flag:
                    meta[key] = flag - 1
            db.update(args.id, metadata=meta)
        try:
            print(f"#{args.id} -> {approvals.approve(db, args.id, 'cli', accept_unsourced=args.accept_unsourced,
                                                                accept_unevaluated=args.accept_unevaluated)}")
        except ValueError as e:
            raise SystemExit(str(e))
    elif args.cmd == "reject":
        if not db.get(args.id):
            raise SystemExit(f"No video {args.id}")
        approvals.reject(db, args.id, args.note)
        print(f"#{args.id} rejected")
    elif args.cmd == "improve":
        from .schemas import Script
        from .stages import scorer
        v = db.get(args.id)
        if not v or not v.get("script"):
            raise SystemExit(f"Video {args.id} has no script to improve")
        if v["status"] not in (Status.SCRIPT_READY, Status.SCRIPT_NEEDS_REVIEW, Status.EVALUATION_FAILED, Status.NEEDS_HUMAN,
                               Status.BRIEF_APPROVED):
            raise SystemExit(f"Video {args.id} is {v['status']}: improve works on scripts not yet approved")
        score = scorer.write_and_improve(cfg, db, LLM(cfg), v, start=Script.model_validate(v["script"]),
                                         patience=args.patience, attempts=args.rounds, force=args.force)
        fresh = db.get(args.id)
        print(f"#{args.id} quality {score} -> {fresh['status']} (review: {cfg.video_dir(args.id) / 'script_review.md'})")
    elif args.cmd == "rebrief":
        import shutil
        from .stages import analytics as an, brief as brief_stage, research
        v = db.get(args.id)
        if not v or v["status"] not in (Status.BRIEF_READY, Status.IDEA_APPROVED):
            raise SystemExit(f"Video {args.id} is {v and v['status']}: rebrief works before the brief is approved")
        d = cfg.video_dir(args.id)
        (d / "_review").mkdir(parents=True, exist_ok=True)
        if (d / "brief.json").exists():   # the earlier brief is kept, never overwritten
            n = len(list((d / "_review").glob("brief_before_rebrief_*.json"))) + 1
            shutil.copyfile(d / "brief.json", d / "_review" / f"brief_before_rebrief_{n}.json")
        llm = LLM(cfg)
        found = research.ensure(cfg, llm, v, d)
        b = brief_stage.make(cfg, llm, v, an.lessons_for_writer(cfg, db), found["text"], args.story)
        path = brief_stage.save(d, b)
        problems = brief_stage.problems(b)
        db.set_status(args.id, Status.BRIEF_READY, f"brief planned again around: {args.story[:120]}"
                      + (f"; problems: {'; '.join(problems)}" if problems else ""))
        print(f"#{args.id} brief: {path}" + (f"\n  problems: {problems}" if problems else ""))
    elif args.cmd == "research":
        from .stages import research
        v = db.get(args.id)
        if not v:
            raise SystemExit(f"No video {args.id}")
        found = research.ensure(cfg, LLM(cfg), v, cfg.video_dir(args.id), force=True)
        if found["error"]:
            raise SystemExit(f"Research failed: {found['error']}")
        db.note(args.id, f"web research redone: {found['sources']} source(s), {found['confirmed']} confirmed on their pages")
        print(f"#{args.id}: {found['sources']} sources, {found['confirmed']} confirmed on their pages. "
              f"Read {cfg.video_dir(args.id) / 'research.md'}")
        for p in found["problems"]:
            print(f"  - {p}")
        if v["status"] in (Status.SCRIPT_READY, Status.SCRIPT_NEEDS_REVIEW, Status.EVALUATION_FAILED, Status.NEEDS_HUMAN):
            print(f"The script's fact check uses it next time: python -m ytauto improve {args.id}")
    elif args.cmd == "title":
        from .stages import title_plan
        v = db.get(args.id)
        if not v:
            raise SystemExit(f"No video {args.id}")
        if problems := title_plan.title_problems(cfg, args.title):
            raise SystemExit("Title not locked: " + "; ".join(problems))
        db.update(args.id, idea=(v["idea"] or {}) | {"chosen_title": args.title}, title=args.title)
        db.note(args.id, f"title locked: {args.title}")
        print(f"#{args.id} title locked: {args.title}")
    elif args.cmd == "retry":
        if not db.get(args.id):
            raise SystemExit(f"No video {args.id}")
        if db.get(args.id)["status"] == Status.QA_FAILED:
            db.set_status(args.id, Status.SCRIPT_APPROVED, "retry render")
            print(f"#{args.id} queued for re-render on the next run")
        else:   # a stage paused after repeated failures: any new event ends the streak
            db.note(args.id, "retry requested")
            print(f"#{args.id} will be tried again on the next run")
    elif args.cmd == "report":
        print(analytics.report(cfg, db, args.snapshot))
    elif args.cmd == "virality":
        from .stages import virality
        try:
            print(f"Wrote {virality.rescore(cfg, db, LLM(cfg), args.id)}")
        except ValueError as e:
            raise SystemExit(str(e))
    elif args.cmd == "studio":
        v = db.get(args.id)
        if not v or not v.get("youtube_id"):
            raise SystemExit(f"Video {args.id} isn't published")
        from datetime import datetime, timezone
        meta = (v.get("metadata") or {}) | {"studio": {"impressions": args.impressions, "ctr": args.ctr,
                                                       "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                                       "note": "lifetime numbers from YouTube Studio as of recorded_at"}}
        db.update(args.id, metadata=meta)
        db.note(args.id, f"Studio numbers recorded: {args.impressions:,} impressions, {args.ctr}% CTR")
        print(f"#{args.id}: recorded {args.impressions:,} impressions at {args.ctr}% CTR")
    elif args.cmd == "credits":
        from .stages import flow_credits
        d = cfg.video_dir(args.id)
        if args.line is not None:
            if args.credits is None:
                raise SystemExit("--credits is required with --line")
            flow_credits.record(d, args.line, args.credits, args.outcome, args.note)
        print(flow_credits.report(d))
    elif args.cmd == "prompts":
        _check_prompts(args, cfg, db)
    elif args.cmd == "playlists":
        _playlists(cfg, db)
    elif args.cmd == "calls":
        from .llm import call_summary
        print(call_summary(args.video))
    elif args.cmd == "diagnose":
        for v in db.by_status(*UPLOADED):
            snaps = db.metrics(v["id"])
            latest = next((snaps[k] for k in reversed(list(analytics.SNAPSHOTS)) if k in snaps), None)
            dx = analytics.diagnose(v, latest, (v.get("metadata") or {}).get("studio"), limits=analytics.diagnosis_limits(cfg))
            print(f"#{v['id']} {v['title']}\n  stages: {', '.join(dx['stages']) or 'none clearly'} (confidence {dx['confidence']})")
            for e in dx["evidence"]:
                print(f"  - {e}")
            for u in dx["unknown"]:
                print(f"  - unknown: {u}")
    elif args.cmd == "performance":
        if not (db.get(args.id) or {}).get("youtube_id"):
            raise SystemExit(f"Video {args.id} isn't uploaded, so it has no performance to review")
        analytics.collect(cfg, db, LLM(cfg))
        mature = any(k in db.metrics(args.id) for k in ("7d", "28d"))   # lessons only from a week of data or more
        print(f"Wrote {analytics.review(cfg, db, db.get(args.id), LLM(cfg) if mature else None)}")
    elif args.cmd == "auth-youtube":
        from .youtube_auth import credentials
        credentials(interactive=True)
        print("YouTube authorised; token saved to config/token.json")

def _playlists(cfg, db: DB) -> None:
    """`playlists`: each uploaded video not yet in its pillar's playlist is added (new uploads are added by the upload
    itself). Recorded in metadata["upload"]["playlist"], so running it again adds nothing twice."""
    from .db import UPLOADED
    from .stages import upload
    todo = [v for v in db.by_status(*UPLOADED) if v.get("youtube_id") and not ((v.get("metadata") or {}).get("upload") or {}).get("playlist")]
    if cfg.dry_run:
        for v in todo:
            print(f"#{v['id']} would go into {(cfg.niche['pillars'].get(v.get('pillar') or '') or {}).get('label', 'no playlist (no pillar)')}")
        return
    from .youtube_auth import youtube
    yt = youtube()
    for v in todo:
        if not (pid := upload.add_to_playlist(cfg, yt, v, v["youtube_id"])):
            print(f"#{v['id']}: no playlist (playlists off, or no pillar)")
            continue
        meta = v.get("metadata") or {}
        db.update(v["id"], metadata=meta | {"upload": (meta.get("upload") or {}) | {"playlist": pid}})
        db.note(v["id"], f"added to the {cfg.niche['pillars'][v['pillar']]['label']} playlist ({pid})")
        print(f"#{v['id']} added to {cfg.niche['pillars'][v['pillar']]['label']}")


def _check_prompts(args: argparse.Namespace, cfg, db: DB) -> None:
    """`prompts <id> --file F`: Gate 1 for a prompt file written outside the pipeline. Writes
    media/<id>/ai_clips/CHECKED_PROMPTS.md (an earlier one is moved to _review/) and records passed and repaired prompts
    for the clip check. The file you gave is only read."""
    from datetime import datetime
    from pathlib import Path

    from .schemas import Script
    from .stages import script as script_stage
    from .stages import visual_plan
    v = db.get(args.id)
    if not v or not v.get("script"):
        raise SystemExit(f"Video {args.id} has no script to check prompts against")
    src = Path(args.file)
    if not src.is_file():
        raise SystemExit(f"No prompt file at {src}")
    prompts = visual_plan.read_prompt_file(src.read_text(encoding="utf-8"))
    if not prompts:
        raise SystemExit(f"No prompts found in {src}: each needs a heading such as '## Line 01' or '## line_000.mp4' "
                         "followed by the prompt (a ```text block or a paragraph)")
    script, d = Script.model_validate(v["script"]), cfg.video_dir(args.id)
    results = visual_plan.check_prompts(cfg, LLM(cfg), script, d, prompts, script_stage.FLOW_STYLE)
    out = d / "ai_clips" / "CHECKED_PROMPTS.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        (d / "_review").mkdir(parents=True, exist_ok=True)
        out.replace(d / "_review" / f"CHECKED_PROMPTS_before_{datetime.now():%Y%m%d_%H%M%S}.md")
    out.write_text(visual_plan.checked_report(script, results, src.name), encoding="utf-8")
    counts: dict[str, int] = {}
    for r in results.values():
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print(f"{len(results)} prompt(s) checked: " + ", ".join(f"{n} {k}" for k, n in counts.items()))
    print(f"Report and prompts to use: {out}")
    db.note(args.id, f"prompt file {src.name} checked: " + ", ".join(f"{n} {k}" for k, n in counts.items()))

if __name__ == "__main__":
    main()

"""The orchestrator: advances every video one stage per run. Safe to run on a schedule."""
from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import shutil
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from . import approvals, niche, publishing, quota
from .config import Config
from .db import DB, UPLOADED, Status
from .llm import LLM
from .llm import labels as llm_labels
from .schemas import Script
from .stages import analytics, assets, captions, graphics, metadata, qa, render, review, scorer, shorts, upload, virality, voice
from .stages import brief as brief_stage
from .stages import realign, research, visual_plan
from .stages import thumbnail_plan, title_plan
from .stages import script as script_stage


@dataclasses.dataclass
class _Production:
    """One produce run's shared state, read and updated by the steps below (they were closures inside produce)."""
    cfg: Config
    db: DB
    llm: LLM
    video: dict
    d: Path
    script: Script
    script_sha: str
    timings: dict
    chapters: list
    background: Path
    log: list[str] = dataclasses.field(default_factory=list)
    shots: list[dict] = dataclasses.field(default_factory=list)
    credits: list[str] = dataclasses.field(default_factory=list)
    meta: dict | None = None
    thumb_issues: list[dict] = dataclasses.field(default_factory=list)

    @property
    def v(self) -> dict:
        return self.cfg.settings["virality"]


def _prepare(cfg: Config, db: DB, llm: LLM, video: dict) -> _Production:
    """Line ids and renumbering, narration (reused while the spoken text is unchanged), captions, literal visual
    notes and explainer graphics: everything before the footage."""
    d = cfg.video_dir(video["id"])
    script = Script.model_validate(video["script"])
    if script_stage.ensure_ids(script):   # a script from before line ids: number them once, in place
        db.update(video["id"], script=script.model_dump())
    if moved := realign.run(d, script):   # lines cut, added or moved since the files were numbered: renumber them
        db.note(video["id"], moved[:500])
    script_sha = script_stage.voice_hash(script)
    old = video.get("timings") or {}
    if old.get("script_sha") == script_sha and (d / "voice.mp3").exists():
        timings = old   # a re-render of the same script keeps its voiceover
    else:
        timings = voice.synthesize(cfg, script, d) | {"script_sha": script_sha}
        db.update(video["id"], timings=timings)   # saved now, so a stopped run doesn't re-record it
        if not cfg.dry_run and (wpm := niche.record_pace(cfg, video["id"], len(script.narration().split()), timings)):
            db.note(video["id"], f"narration measured at {wpm} words a minute (future word targets use the measured pace)")
    captions.write_srt(timings, d / "captions.srt")

    # Visual notes that use a stand-in for a named real subject ("woodlouse" for a giant isopod) ask for the
    # real thing instead, once per script: research libraries often have it.
    literal_done = d / "_review" / "literal_visuals.done"
    if not cfg.dry_run and not literal_done.exists():
        if changed := script_stage.literal_visuals(cfg, llm, script):
            db.update(video["id"], script=script.model_dump())
            db.note(video["id"], f"{changed} stand-in visual note(s) replaced by the real subject")
        literal_done.parent.mkdir(parents=True, exist_ok=True)
        literal_done.write_text(str(changed), encoding="utf-8")

    if not cfg.dry_run and (n := graphics.plan(cfg, llm, script, d)):
        db.note(video["id"], f"{n} explainer graphic(s) planned")

    # Packaging: titles, description, thumbnails; thumbnails that contradict the video are rewritten.
    return _Production(cfg, db, llm, video, d, script, script_sha, timings, captions.chapters(script, timings),
                       d / "thumb_bg.jpg")


def _package(p: _Production, feedback: list[str]) -> tuple[dict, list[dict]]:
    """Titles, description, thumbnails and A/B pairs; thumbnails the review flags are redone (3 rounds at most)."""
    cfg, llm, script, d = p.cfg, p.llm, p.script, p.d
    avoid: list[str] = []
    # Titles are their own stage (title_plan.md): 20 scored candidates from the whole script, checked against
    # what already ranks on YouTube; the top five become the title options, the recommended one first.
    tiplan = title_plan.ensure(cfg, llm, script, d, p.db, [f for f in feedback if "title" in f.lower()])
    for rnd in range(1, 4):
        tags = shorts.hashtags(cfg, llm, script, d)
        meta = metadata.generate(cfg, llm, script, p.chapters, p.credits, avoid, feedback, tags["long"], tiplan.get("seo"))
        if top := title_plan.top_titles(tiplan):   # topped up from the metadata stage's titles if fewer than five pass
            meta["titles"] = list(dict.fromkeys(top + meta["titles"]))[:5]
        if locked := script_stage.locked_title(p.video):   # the title you chose comes first, whatever the plan ranks
            meta["titles"] = list(dict.fromkeys([locked] + meta["titles"]))[:5]
        # Which plan strategy each offered title came from, for every video: it used to be recorded only when a title
        # was locked, so results by strategy (analytics, the title planner) missed most videos (AUD-33).
        meta["title_strategies"] = {c["title"]: c["strategy"] for c in tiplan.get("candidates", []) if c["title"] in meta["titles"]}
        meta["hashtags"], meta["short_hashtags"] = tags["long"], tags["short"]
        meta["thumbnail_texts"] = list(dict.fromkeys([script.thumbnail_text, *meta["thumbnail_texts"]]))[:3]
        custom = d / "thumb_custom.jpg"   # a made background (Nano Banana) beats a drawn or stock one, undimmed
        if custom.exists():
            shutil.copyfile(custom, p.background)
        elif symbol := graphics.load(d)["symbol"]:   # an abstract subject: a drawn background, not a stock photo
            graphics.thumbnail_bg(symbol, p.background)
        elif not assets.thumbnail_photo(cfg, meta["thumbnail_query"], p.background):
            p.background = next((d / f"shot_{i:03d}.jpg" for i, s in enumerate(p.shots) if not s["label"]), d / "shot_000.jpg")
        background = p.background
        # Concepts planned from the whole script (thumbnail_plan.md): the recommendation and two A/B alternatives,
        # each on the image made from its own prompt when you've saved one (thumb_concept_<n>.jpg).
        tplan = thumbnail_plan.ensure(cfg, llm, script, meta["titles"], d, feedback + [f"rejected: {a}" for a in avoid])
        picks = thumbnail_plan.chosen_concepts(tplan)
        level = 1.0   # never dim the whole picture; metadata.thumbnails shades only behind the text
        if picks:
            meta["thumbnail_texts"] = [c["text"] for c in picks]
            meta["thumbnail_concepts"] = [{k: c[k] for k in ("index", "approach", "score", "text", "central_idea")} for c in picks]
            bgs = [thumbnail_plan.background_for(d, c, background) for c in picks]
            meta["thumbnails"] = metadata.thumbnails(meta["thumbnail_texts"], background, d, level, bgs,
                                                     [1.0 if b != background else level for b in bgs])
            meta["thumbnail_mobile"] = [thumbnail_plan.mobile_check(d / t, c["text"]) for t, c in zip(meta["thumbnails"], picks)]
        else:
            meta["thumbnails"] = metadata.thumbnails(meta["thumbnail_texts"], background, d, level)
        # A/B pairs for YouTube's Test & Compare: the title plan's three strongest strategies, each with a thumbnail.
        meta["ab_pairs"] = [{"title": t["title"], "strategy": t["strategy"], "thumbnail": meta["thumbnails"][k]}
                            for k, t in enumerate(title_plan.ab_titles(tiplan)) if k < len(meta["thumbnails"])]
        thumb_issues = review.thumbnails(cfg, llm, script, meta, d)
        p.log.append(f"Packaging {rnd}: {len(meta['titles'])} titles of 60 characters or fewer, {len(thumb_issues)} thumbnail(s) flagged")
        if not thumb_issues and (len(meta["titles"]) == 5 or cfg.dry_run):
            break
        avoid += [f"{meta['thumbnail_texts'][i['thumb'] - 1]} ({i['problem']})" for i in thumb_issues]
    meta["chosen_title"], meta["chosen_thumbnail"] = 0, 0
    return meta, thumb_issues


def _judge(p: _Production, report: dict, issues: list[dict], rendered: bool) -> tuple[dict, dict, list[dict]]:
    """Quality checklist, Virality Score (docs/VIRALITY_CHECKLIST.md) and mandatory gates. Runs before the render
    on the planned shots, and after it on the finished video."""
    cfg, llm, script, video, d = p.cfg, p.llm, p.script, p.video, p.d
    if p.meta is None:
        p.meta, p.thumb_issues = _package(p, [])

    def quality() -> dict:
        return review.checklist(cfg, script, video.get("script_score"), p.timings, p.shots, p.meta, report,
                                issues, p.thumb_issues, d, rendered)

    checklist = quality()
    vir = virality.score(cfg, llm, script, video, p.shots, p.meta, report, checklist, d, rendered)
    stage = "after the render" if rendered else "before the render"
    p.log.append(f"Virality score {stage}: {vir['score']:.0f}/100 ({vir['band']})")
    b = virality.category(vir, "packaging")
    if b and b["points"] < 0.8 * b["max"] and not cfg.dry_run:   # weak title/thumbnail: cheap to redo, so redo it
        p.meta, p.thumb_issues = _package(p, virality.packaging_fixes(vir))
        checklist = quality()
        vir = virality.score(cfg, llm, script, video, p.shots, p.meta, report, checklist, d, rendered)
        p.log.append(f"Title and thumbnail rewritten from the reviewer's notes: virality score {vir['score']:.0f}/100")
    gate_list = virality.gates(cfg, llm, script, p.meta, report, checklist, vir, p.shots, d, rendered, video)
    for note in virality.production_fixes(vir) + virality.research_notes(vir):
        p.log.append(f"Needs production or research, not a script rewrite: {note[:200]}")
    review.write_report(checklist, p.log, d / "checklist.md")
    virality.write_report(vir, gate_list, p.log, d / "virality.md")
    p.meta.pop("approval", None)   # a new evaluation means a new version: any earlier approval no longer applies
    p.meta["checklist"], p.meta["virality"] = checklist, virality.to_json(vir, gate_list)
    p.db.update(video["id"], timings=p.timings, metadata=p.meta, qa=report)
    return checklist, vir, gate_list


def _revise_or_fail(p: _Production, report: dict, checklist: dict, vir: dict, gate_list: list[dict], rendered: bool) -> bool:
    """Below the score threshold: revise the script where it failed (hook, storytelling, retention, shareability)
    and produce it again, a limited number of times. Facts, sources and structure stay."""
    cfg, db, llm, script, video, d, v = p.cfg, p.db, p.llm, p.script, p.video, p.d, p.v
    gates_ok = all(g["status"] in ("PASS", "PENDING") for g in gate_list) and vir["status"] != publishing.EVALUATION_ERROR
    strong = vir["score"] >= v["min_score"]
    revised_file = d / "_review" / "virality_revisions.txt"
    revised = int(revised_file.read_text()) if revised_file.exists() else 0
    fixes = virality.revision_fixes(vir)
    sc = scorer.scoring(cfg)
    within_budget = db.rewrite_count(video["id"], scorer.REWRITE_LABELS) < sc["max_total_rewrites"]
    if (not strong and gates_ok and checklist["passed"] and fixes and revised < v["auto_revise_rounds"] and within_budget
            and not cfg.dry_run):
        new = script_stage.improve(cfg, llm, script, fixes + [
            "Keep every fact, number and source, the section headings, on-screen labels, the storytelling style and "
            "the length. Set pace and pause_after on every line, including any line you change."])
        s_score, card, s_issues = scorer.evaluate(cfg, llm, new)
        # AI clips are matched by line number, so a revision must keep the line count.
        clips_fit = len(new.lines()) == len(script.lines()) or not (d / "ai_clips").exists()
        # Never a lower score: until 2026-11-27 a revision up to 2 points lower (scoring.regression) replaced the script.
        worse = ([f"quality fell {video['script_score']} -> {s_score}"]
                 if video.get("script_score") is not None and s_score < video["script_score"] else [])
        why = "; ".join(s_issues + worse + scorer.under_minimum(cfg, card) + ([] if clips_fit else ["the line count changed"]))
        db.add_script_version(video["id"], new.model_dump(), s_score, card.model_dump() | {
            "label": "virality revision", "kept": not why, "why": why or f"revised for {len(fixes)} failed item(s)"})
        if not why:
            revised_file.write_text(str(revised + 1))
            db.update(video["id"], script=new.model_dump(), script_score=s_score,
                      score_card=card.model_dump() | {"structural_issues": s_issues})
            db.note(video["id"], f"virality {vir['score']:.0f}/100: script revised for {len(fixes)} failed item(s)")
            return produce(cfg, db, llm, db.get(video["id"]))

    failed = ([c["name"] for c in report["checks"] if not c["ok"]] + [i["id"] for i in checklist["items"] if not i["ok"]]
              + [f"gate {g['id']} {g['status']}" for g in gate_list if g["status"] not in ("PASS", "PENDING")]
              + ([f"virality evaluation error: {'; '.join(vir['errors'][:2])[:200]}"] if vir["status"] == publishing.EVALUATION_ERROR else [])
              + ([] if strong else [f"virality {vir['score']:.0f}/100 < {v['min_score']}"]))
    stage = "" if rendered else "before the render, nothing rendered; "
    db.set_status(video["id"], Status.QA_FAILED, f"failed {stage}{', '.join(failed)} (see checklist.md and virality.md)")
    return False


def _save_review(p: _Production, issues: list[dict]) -> None:
    (p.d / "_review" / "issues.json").write_text(json.dumps(issues, indent=1), encoding="utf-8")
    (p.d / "_review" / "shots.json").write_text(json.dumps(   # what each shot used, for diagnosing a failed item
        [{"shot": i, "line": s["line"], "visual": s["visual"], "origin": s.get("origin"), "source": s.get("source_key"),
          "start": s.get("clip", {}).get("start"), "still": s.get("still")} for i, s in enumerate(p.shots)], indent=1), encoding="utf-8")


def produce(cfg: Config, db: DB, llm: LLM, video: dict) -> bool:
    """Voice -> captions -> storyboard -> visuals -> metadata/thumbnails -> quality checklist
    (docs/QUALITY_CHECKLIST.md), Virality Score and gates on the planned shots -> render -> QA -> the same checks on
    the finished video. Footage and thumbnails that fail review are replaced, up to review.max_rounds times; it
    reaches you only if every checklist item passes. The steps are _prepare, the footage rounds below, _package,
    _judge and _revise_or_fail, sharing one _Production."""
    p = _prepare(cfg, db, llm, video)
    d, script, timings, v, log = p.d, p.script, p.timings, p.v, p.log

    # Gate 2: every Flow clip saved since the last run is checked against the scene it was made for, from frames across
    # the whole clip, before any of it is used. A rejected clip is moved aside and its line asks for a new one.
    if not cfg.dry_run and (bad := visual_plan.check_new_clips(cfg, llm, script, d)):
        db.note(video["id"], "AI clip(s) rejected: " + "; ".join(f"line {i}: {why[:120]}" for i, why in bad.items())[:500])

    # Footage: pick, review every shot as the viewer will see it, swap out rejects; check; render; review the render.
    rounds = cfg.settings["review"]["max_rounds"]
    reject_file = d / "review_exclude.json"
    rejected = json.loads(reject_file.read_text(encoding="utf-8")) if reject_file.exists() else []
    rewrites = 0
    checked = False
    for rnd in range(1, rounds + 1):
        p.shots = render.storyboard(script, timings, render.shot_seconds(cfg))
        p.credits = assets.make_shots(cfg, p.shots, d, llm, topic=script.title)
        # Lines with no footage of their own: their visual notes ask for things stock doesn't have. Rewrite those
        # notes from the narration (twice at most) and pick again before reviewing.
        while (bare := review.uncovered_lines(p.shots)) and rewrites < 2 and not cfg.dry_run:
            rewrites += 1
            changed = script_stage.revisualize(cfg, llm, script, bare)
            log.append(f"Round {rnd}: {len(bare)} line(s) without footage of their own, {changed} visual note(s) rewritten")
            if not changed:
                break
            db.update(video["id"], script=script.model_dump())
            p.shots = render.storyboard(script, timings, render.shot_seconds(cfg))
            p.credits = assets.make_shots(cfg, p.shots, d, llm, topic=script.title)
        issues = review.settle(d, p.shots, review.footage(cfg, llm, script, p.shots, d))   # passed footage stays passed
        swap = [k for k in review.rejections(p.shots, issues) if k not in rejected]
        log.append(f"Round {rnd}, shots: {len(issues)} flagged, {len(swap)} stock result(s) swapped out")
        if swap and rnd < rounds:
            rejected += swap
            reject_file.write_text(json.dumps(rejected, indent=1), encoding="utf-8")
            continue
        # Only relevant footage goes in: a line stock can't show is made in Google Flow, then the run resumes.
        if (need := review.lines_needing_clips(p.shots, issues)) and not cfg.dry_run:
            _save_review(p, issues)
            plans = visual_plan.request_clips(cfg, llm, script, need, d, script_stage.FLOW_STYLE)
            carded = [i for i in need if plans[i].get("route") == "graphic"]
            if carded and len(carded) == len(need) and rnd < rounds:   # all explainer cards now: no Flow clip needed
                log.append(f"Round {rnd}: {len(carded)} line(s) shown as explainer cards instead of Flow clips")
                continue
            held = [i for i in need if not plans[i]["approved"] and plans[i].get("route") != "graphic"]
            if held:
                db.note(video["id"], f"no relevant AI prompt after repairs for line(s) {held}: listed in NEEDED.md for you to decide")
            flow = len(need) - len(carded) - len(held)
            db.set_status(video["id"], Status.CLIPS_NEEDED, f"{len(need)} line(s) have no relevant Pixabay clip: {flow} to "
                          f"make in Google Flow from ai_clips/NEEDED.md (a pilot batch first if earlier clips failed), "
                          f"{len(carded)} now explainer cards, {len(held)} for you to decide; then approve to resume")
            return False
        # Everything that doesn't need the finished file is checked first, so a failure costs no render.
        if not checked and not cfg.dry_run:
            checked = True
            _save_review(p, issues)
            planned = {"passed": True, "checks": []}
            checklist, vir, gate_list = _judge(p, planned, issues, rendered=False)
            pre_ok = vir["status"] != publishing.EVALUATION_ERROR and all(g["status"] in ("PASS", "PENDING") for g in gate_list)
            margin = float(v.get("pre_render_margin", 0) or 0)   # an estimate: items that need the render aren't scored yet
            if not (checklist["passed"] and pre_ok and vir["score"] >= v["min_score"] - margin):
                return _revise_or_fail(p, planned, checklist, vir, gate_list, rendered=False)
            if vir["score"] < v["min_score"]:
                log.append(f"Estimate {vir['score']:.0f}/100 is within {margin:g} of {v['min_score']}: rendering; "
                           "the finished video must reach the full score")
        publishing.mark_render(d, "rendering", p.script_sha)
        render.render(cfg, p.shots, d)
        publishing.mark_render(d, "done", p.script_sha)
        report = qa.check(cfg, d, timings["duration"])
        seen = {(i["shot"], i["problem"]) for i in issues}
        # The render's frames go through the same settle as the shot review: an off-topic call on footage already passed
        # for its line is a re-judgment, not a fault. Before, it excluded that line's only approved clip on every render
        # and the line fell back to filler that failed (video #10: lines 22, 32, 46, 77, one or two per run).
        final = [i for i in review.final_frames(cfg, llm, script, p.shots, d) if (i["shot"], i["problem"]) not in seen]
        issues = review.settle(d, p.shots, issues + final)
        _save_review(p, issues)
        swap = [k for k in review.rejections(p.shots, issues) if k not in rejected]
        log.append(f"Round {rnd}, render: QA {'passed' if report['passed'] else 'failed'}, "
                   f"{len(issues)} flagged shot(s) in total, {len(swap)} more to swap out")
        rejected += swap   # kept even after the last round, so the next run starts without them
        reject_file.write_text(json.dumps(rejected, indent=1), encoding="utf-8")
        if not swap or rnd == rounds:
            break
        p.meta = None   # the footage changes, so the description's credits are rebuilt

    checklist, vir, gate_list = _judge(p, report, issues, rendered=True)
    meta = p.meta
    # A dry run's placeholder script and tone can't meet content items, so there the checklists only report.
    # Ready for you only when every gate but your approval passed on this render (publishing.decide).
    if report["passed"] and ((checklist["passed"] and virality.ready_for_human(vir, gate_list) and vir["score"] >= v["min_score"])
                             or cfg.dry_run):
        if not cfg.dry_run and cfg.niche["shorts"].get("enabled", True):
            try:
                meta["short"] = shorts.make(cfg, llm, script, timings, d, meta["short_hashtags"])
            except Exception as e:   # the video is finished and checked; it goes on without a Short
                meta.pop("short", None)
                db.note(video["id"], f"no Short this time: {type(e).__name__}: {e}"[:400])
            db.update(video["id"], metadata=meta)
        db.set_status(video["id"], Status.READY_FOR_REVIEW,
                      f"QA, quality checklist and gates passed; virality score {vir['score']:.0f}/100")
        return True
    return _revise_or_fail(p, report, checklist, vir, gate_list, rendered=True)


def publish(cfg: Config, db: DB, video: dict) -> None:
    """Upload, only if the publishing decision is APPROVED (upload.upload checks it itself). A blocked video goes back
    to you with the reasons instead of retrying every run."""
    def record(**step) -> None:   # called by the upload after each step that succeeded
        meta = db.get(video["id"])["metadata"]
        meta["upload"] = (meta.get("upload") or {}) | step
        ids = {"youtube_id": step["video_id"], "publish_at": step["publish_at"]} if "video_id" in step else {}
        db.update(video["id"], metadata=meta, **ids)
        if ids:
            db.note(video["id"], f"uploaded {step['video_id']} (thumbnail and captions next)")

    try:
        taken = [v["publish_at"] for v in db.by_status(*UPLOADED) if v["id"] != video["id"]]
        vid, publish_at = upload.upload(cfg, video, cfg.video_dir(video["id"]), record, taken)
    except publishing.PublishBlocked as e:
        db.set_status(video["id"], Status.READY_FOR_REVIEW, f"{str(e)[:400]} -> rescore (python -m ytauto virality "
                      f"{video['id']}) and approve again once it passes")
        raise
    db.update(video["id"], youtube_id=vid, publish_at=publish_at)
    db.set_status(video["id"], Status.SCHEDULED, f"uploaded {vid}, publishes {publish_at}")
    if (video["metadata"].get("short") or {}) and not video["metadata"]["short"].get("youtube_id"):
        try:   # the full video is already up, so a failed Short must not make it upload twice
            upload_pending_short(cfg, db, db.get(video["id"]))
        except Exception as e:
            db.note(video["id"], f"Short upload failed: {type(e).__name__}: {e} (tried again on the next runs while the "
                    "video is still scheduled)"[:500])


SHORT_CUTOFF = timedelta(minutes=30)   # closer than this to the video's publish time, a Short can't be scheduled with it


def upload_pending_short(cfg: Config, db: DB, video: dict) -> str:
    """Uploads the video's Short, scheduled with the video; raises on failure (the caller decides what that means).
    `upload.upload_short` checks the publishing decision itself. Returns the Short's YouTube id."""
    short = video["metadata"]["short"]
    short_id = upload.upload_short(cfg, short, cfg.video_dir(video["id"]), video["youtube_id"], video["publish_at"], video)
    db.update(video["id"], metadata=db.get(video["id"])["metadata"] | {"short": short | {"youtube_id": short_id}})
    db.note(video["id"], f"Short uploaded {short_id}")
    return short_id


def short_state(video: dict, now: datetime | None = None, delay_days: float = 0) -> str:
    """"retry" for a Short that failed to upload and can still go out on time, "too_late" once its slot (the video's
    publish time plus upload.short_delay_days, `delay_days`) is about to pass (YouTube can't schedule into the past),
    "" when there is nothing to do."""
    short = (video.get("metadata") or {}).get("short") or {}
    if not short or short.get("youtube_id") or short.get("not_uploaded") or not video.get("youtube_id"):
        return ""
    when = datetime.fromisoformat(str(video.get("publish_at") or "").replace("Z", "+00:00")) if video.get("publish_at") else None
    if when is None or when + timedelta(days=delay_days) - (now or datetime.now(timezone.utc)) < SHORT_CUTOFF:
        return "too_late"
    return "retry"


def _script_message(v: dict) -> str:
    card = v["score_card"] or {}
    scores = ", ".join(f"{s['criterion']} {s['score']}" for s in card.get("scores", []))
    issues = "; ".join((card.get("approval") or card.get("structural_issues") or [])[:5])
    topic = (card.get("topic_potential") or {}).get("score")
    return (f"Script #{v['id']} [{v['status']}] quality {v['script_score']}/100, topic potential "
            f"{'unknown' if topic is None else topic}\n{v['title']}\n{scores}\n"
            f"{issues}\nReview: python -m ytauto show {v['id']}")


def _final_message(cfg: Config, v: dict) -> str:
    """The final checkpoint's message, with what to do in YouTube Studio after the upload (the API can't): the
    thumbnails for Test & compare, the comment to pin, the end screen."""
    meta, d = v["metadata"], cfg.video_dir(v["id"])
    thumbs = ", ".join(str(d / t) for t in meta.get("thumbnails") or [])
    pin = f"\nComment to post and pin once it is public: {meta['pinned_comment']}" if meta.get("pinned_comment") else ""
    return (f"Video #{v['id']} ready for final review\n{meta['titles'][0]}\n"
            f"File: {d / 'final.mp4'}\n"
            f"Title options: {len(meta['titles'])}, thumbnails: {len(meta['thumbnails'])}\n"
            f"Approve (optionally --title N --thumb N): python -m ytauto approve {v['id']}\n"
            f"After the upload, in YouTube Studio: Test & compare with {thumbs or 'the thumbnails'}; an end screen "
            f"(Subscribe + best for viewer) over the last 20 s.{pin}")


@contextlib.contextmanager
def single_run(lock: "Path"):
    """Yields True if this is the only `run`, False if another one holds the lock. Two runs at once would both
    produce, and both upload, the same video. The operating system drops the lock when the process ends, however
    it ends, so a crashed run never blocks the next one."""
    lock.parent.mkdir(parents=True, exist_ok=True)
    f = open(lock, "a+")
    try:
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True
    finally:
        f.close()


def run_once(cfg: Config, db: DB, llm: LLM, log: Callable[[str], None] = print) -> None:
    limit = int((cfg.settings.get("pipeline") or {}).get("max_stage_failures", 3))

    def attempt(v: dict, label: str, fn: Callable[[], object], youtube: bool = False) -> None:
        if (failed := db.error_streak(v["id"], label)) >= limit:
            log(f"#{v['id']} {label} paused: it failed {failed} times in a row. Fix the cause, then: "
                f"python -m ytauto retry {v['id']}")
            return
        if youtube and (until := quota.blocked_until()):   # a stage that needs the quota waits; nothing is spent
            log(f"#{v['id']} {label} waits for the YouTube API quota (resets about {until:%H:%M} UTC)")
            return
        try:
            with llm_labels(video=v["id"], stage=label):   # the call log says which video and stage each call was for
                fn()
        except Exception as e:
            if quota.is_quota_error(e):   # a used-up quota isn't a broken stage: it waits, and never counts to a pause
                until = e.until if isinstance(e, quota.QuotaExhausted) else quota.record()
                log(f"#{v['id']} {label} waits for the YouTube API quota (resets about {until:%H:%M} UTC)")
                db.note(v["id"], f"{label} waiting: YouTube API quota used up until about {until:%Y-%m-%d %H:%M} UTC")
                return
            # one bad video must not stop the others; retried next run, up to the limit
            log(f"#{v['id']} {label} failed: {type(e).__name__}: {e}")
            db.note(v["id"], f"{label} error: {type(e).__name__}: {e}"[:500])
            traceback.print_exc()

    def notify(v: dict, text: str) -> None:   # a message that fails must not undo or fail the stage that succeeded
        if problem := approvals.try_notify(v, text):
            log(problem)

    try:   # Telegram is an optional channel: if it is down, every stage still runs (approve from the CLI meanwhile)
        if n := approvals.poll(db):
            log(f"Applied {n} Telegram decision(s)")
    except Exception as e:
        log(f"Telegram approvals not read this run ({type(e).__name__}: {str(e)[:200]}); the CLI approve still works")

    for v in db.by_status(Status.IDEA_APPROVED):
        def plan(v=v):
            d = cfg.video_dir(v["id"])
            found = research.ensure(cfg, llm, v, d)   # web sources first, so the brief can cite them
            db.note(v["id"], f"web research: {found['sources']} source(s), {found['confirmed']} confirmed on their pages"
                    + (f"; failed: {found['error'][:200]}" if found["error"] else ""))
            b = brief_stage.make(cfg, llm, v, analytics.lessons_for_writer(cfg, db), found["text"])
            path = brief_stage.save(d, b)
            problems = [f"research: {p}" for p in found["problems"]] + brief_stage.problems(b)
            db.set_status(v["id"], Status.BRIEF_READY, f"brief: {path}" + (f"; problems: {'; '.join(problems)}" if problems else ""))
            notify(db.get(v["id"]), f"Brief #{v['id']} ready: {path}\nApprove: python -m ytauto approve {v['id']}")
            log(f"#{v['id']} brief ready" + (f" with problems: {problems}" if problems else ""))
        attempt(v, "brief", plan)

    for v in db.by_status(Status.BRIEF_APPROVED):
        def write(v=v):
            score = scorer.write_and_improve(cfg, db, llm, v)
            fresh = db.get(v["id"])
            notify(fresh, _script_message(fresh))
            log(f"#{v['id']} script scored {score} -> {fresh['status']}")
        attempt(v, "script", write)

    for v in db.by_status(Status.SCRIPT_APPROVED):
        def make(v=v):
            ok = produce(cfg, db, llm, v)
            fresh = db.get(v["id"])
            notify(fresh, _final_message(cfg, fresh) if ok else
                             f"Video #{v['id']} failed the quality checklist: see {cfg.video_dir(v['id']) / 'checklist.md'}")
            log(f"#{v['id']} rendered -> {fresh['status']}")
        attempt(v, "produce", make)

    # Shorts that failed to upload with their video: tried again (paused like any stage after repeated failures)
    # while the video is still scheduled; after that, you are told once to upload short.mp4 yourself.
    for v in db.by_status(*UPLOADED):
        if (state := short_state(v, delay_days=cfg.settings["upload"].get("short_delay_days") or 0)) == "retry":
            attempt(v, "short", lambda v=v: log(f"#{v['id']} Short uploaded {upload_pending_short(cfg, db, v)}"), youtube=True)
        elif state == "too_late":
            db.update(v["id"], metadata=v["metadata"] | {"short": v["metadata"]["short"] | {"not_uploaded": True}})
            db.note(v["id"], f"the Short was not uploaded before the video's publish time; upload "
                    f"{cfg.video_dir(v['id']) / v['metadata']['short'].get('file', 'short.mp4')} yourself if you want it")

    for v in db.by_status(Status.FINAL_APPROVED):
        attempt(v, "upload", lambda v=v: (publish(cfg, db, v), log(f"#{v['id']} scheduled")), youtube=True)

    try:
        if saved := analytics.collect(cfg, db, llm):
            log(f"Saved {saved} analytics snapshot(s)")
    except Exception as e:
        if quota.is_quota_error(e):
            quota.record()   # the uploads and Shorts after this run wait too, instead of failing one by one
        log(f"analytics failed: {e}")

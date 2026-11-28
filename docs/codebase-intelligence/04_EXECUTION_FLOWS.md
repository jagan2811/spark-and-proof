# 04. Execution flows

Every workflow starts at the CLI (`python -m ytauto <cmd>`, `ytauto/__main__.py`). Each `main()` call builds
`get_config()` (validated, cached), `DB(cfg.db_path)` (creates tables if missing) and, where needed, `LLM(cfg)`.

## Status machine

```mermaid
stateDiagram-v2
    [*] --> IDEA_PROPOSED: ideas
    IDEA_PROPOSED --> IDEA_APPROVED: approve
    IDEA_APPROVED --> BRIEF_READY: run (research + brief) / rebrief
    BRIEF_READY --> BRIEF_READY: rebrief --story
    BRIEF_READY --> BRIEF_APPROVED: approve (links or --accept-unsourced)
    BRIEF_APPROVED --> SCRIPT_READY: run (script loop passes)
    BRIEF_APPROVED --> SCRIPT_NEEDS_REVIEW: run (limits reached)
    BRIEF_APPROVED --> EVALUATION_FAILED: run (an evaluation errored)
    SCRIPT_NEEDS_REVIEW --> SCRIPT_READY: improve
    EVALUATION_FAILED --> SCRIPT_READY: improve
    SCRIPT_READY --> SCRIPT_APPROVED: approve
    SCRIPT_NEEDS_REVIEW --> SCRIPT_APPROVED: approve
    EVALUATION_FAILED --> SCRIPT_APPROVED: approve --accept-unevaluated
    SCRIPT_APPROVED --> CLIPS_NEEDED: run (lines need Flow clips)
    CLIPS_NEEDED --> SCRIPT_APPROVED: approve (clips saved)
    SCRIPT_APPROVED --> QA_FAILED: run (check or gate failed)
    QA_FAILED --> SCRIPT_APPROVED: retry
    SCRIPT_APPROVED --> READY_FOR_REVIEW: run (all checks pass)
    READY_FOR_REVIEW --> FINAL_APPROVED: approve [--title N --thumb N]
    FINAL_APPROVED --> READY_FOR_REVIEW: run, upload blocked (approval stale)
    FINAL_APPROVED --> SCHEDULED: run (upload)
    SCHEDULED --> PUBLISHED: run (YouTube shows it public)
    PUBLISHED --> PUBLISHED: run (analytics snapshots)
    IDEA_PROPOSED --> REJECTED: reject
    BRIEF_READY --> REJECTED: reject
    SCRIPT_READY --> REJECTED: reject
    READY_FOR_REVIEW --> REJECTED: reject
```

`reject` works from any status (`approvals.reject` does not check). `NEEDS_HUMAN` (legacy) behaves like
`SCRIPT_NEEDS_REVIEW`. `RENDERED` is defined in `db.Status` but never set.

---

## W1. Idea discovery: `ideas`

Trigger: you (daily). Entry: `__main__` → `ideas.propose(cfg, db, llm)`.

1. `ideas.find_outliers(cfg)`: dry run → `_fake_signals()`. Live without `YOUTUBE_API_KEY` → `RuntimeError`.
   For each `(pillar, kind, term)` in `search_plan(cfg)` (≤ `ideas.max_searches`): YouTube `search.list`
   (100 quota units), then `videos.list` and `channels.list` in batches of 50. Keeps videos longer than
   `min_signal_seconds` (180 s), from channels with visible subscriber counts, with
   `views / max(subscribers, 1000) ≥ outlier_ratio`; records age and views/day; sorted by ratio.
2. `niche.distribution(cfg, db)`: pillar mix of the last 30 published videos.
3. One Claude call (`IdeaSlate`, judge effort) with signals, pillar mix and existing titles.
4. Code filters: `primary_pillar` (tie-break rules), `niche.red_lines`, `topics.duplicate_of`.
5. `topics.evaluate` (one Claude call, `TopicEvaluations`) → `topics.verdict` (weighted score, flags,
   `recommended` false when credibility < 5, no central question, or < 2 signal channels).
6. Sorted by `rank_score`; each → `db.create_video(IDEA_PROPOSED, pillar, title, premise, idea JSON, outlier_ratio)`.
7. `approvals.notify` per idea (Telegram, if configured); printed list.

Tables: `videos` (insert), `events` (created). Failure: exceptions propagate to the CLI (no partial rollback; ideas
created before the failure stay).

```mermaid
sequenceDiagram
    actor You
    participant CLI as __main__
    participant I as stages.ideas
    participant YT as YouTube Data API
    participant L as llm.LLM
    participant T as stages.topics
    participant DB as db.DB
    You->>CLI: ideas
    CLI->>I: propose(cfg, db, llm)
    I->>YT: search.list x N, videos.list, channels.list
    YT-->>I: candidates
    I->>I: outlier filter (ratio, ≥180 s, visible subs)
    I->>DB: all() (existing titles), distribution
    I->>L: parse(IdeaSlate)
    L-->>I: ideas
    I->>I: pillar, red lines, duplicates
    I->>T: evaluate(ideas, signals)
    T->>L: parse(TopicEvaluations)
    T-->>I: verdicts
    I->>DB: create_video(IDEA_PROPOSED) per idea
    CLI-->>You: list + Telegram messages
```

## W2. The scheduled run: `run`

Entry: `__main__` → `pipeline.single_run(db/run.lock)` (msvcrt/fcntl non-blocking lock; second run exits) →
`pipeline.run_once(cfg, db, llm)`. Order inside one run:

1. `approvals.poll(db)`: Telegram button presses → `approve`/`reject`.
2. Every `IDEA_APPROVED` → **W3** (label `brief`).
3. Every `BRIEF_APPROVED` → **W4** (label `script`).
4. Every `SCRIPT_APPROVED` → **W5** (label `produce`).
5. Every `FINAL_APPROVED` → **W7** (label `upload`).
6. `analytics.collect` → **W8** (errors printed, never raised).

Each stage call goes through `attempt(v, label, fn)`: skipped when `db.error_streak(id, label) ≥ max_stage_failures`;
an exception is printed, noted as `"<label> error: ..."` and the loop moves to the next video. A video advances at
most one status group per run, but a single stage (the script loop, produce) can take many Claude calls and minutes
to hours. Note the lists are read before each group, so a video moved to `BRIEF_APPROVED` by a Telegram approval in
step 1 is processed in step 3 of the same run.

## W3. Research and brief (`IDEA_APPROVED` → `BRIEF_READY`)

`pipeline.run_once.plan`:

1. `research.ensure(cfg, llm, v, d)`: reuses `research.json` unless forced. Otherwise `scorer.attempt` →
   `research.run`: one Claude call with `web=True` (CLI tools `WebSearch,WebFetch`; the API provider raises).
   Then `research.verify`: `requests.get` each source URL (`page_text`), `found_on` checks each excerpt (exact or
   ≥85% of words in 5-word runs). Writes `research.json`, `research.md`. On failure returns `error` and empty text;
   the brief proceeds without research and says so.
2. `analytics.lessons_for_writer(cfg, db)`: measured results of published videos + tail of `docs/LESSONS.md`.
3. `brief.make`: one Claude call (`Brief`, writer effort); `attach_urls` maps publication names to research URLs.
4. `brief.save` → `brief.json`, `brief.md`; `brief.problems` lists issues.
5. `db.set_status(BRIEF_READY, note with problems)`; `approvals.notify`.

`rebrief <id> --story "..."` (status `IDEA_APPROVED` or `BRIEF_READY`) runs steps 1, 3, 4, 5 with the chosen story
as concept 0, after copying the old `brief.json` to `_review/brief_before_rebrief_<n>.json`.

**Approval** (`approve <id>` at `BRIEF_READY`): `approvals.approve` loads the brief; `brief.unlinked` lists claims
without URL/DOI; refused unless `--accept-unsourced`, which is recorded in the event note.

## W4. Script loop (`BRIEF_APPROVED` → `SCRIPT_READY` / `SCRIPT_NEEDS_REVIEW` / `EVALUATION_FAILED`)

`scorer.write_and_improve(cfg, db, llm, video)`; full state machine, counters and stop reasons in
[ARCHITECTURE.md § The script improvement loop](../../ARCHITECTURE.md#the-script-improvement-loop).

```mermaid
sequenceDiagram
    participant P as pipeline.run_once
    participant S as scorer
    participant W as stages.script
    participant L as llm.LLM
    participant DB as db.DB
    participant F as media folder
    P->>S: write_and_improve(video)
    S->>DB: rewrite_count(id)  (budget across runs)
    S->>F: brief.load, research.load_text
    S->>W: write(brief, lessons, research, earlier_openings)
    W->>L: parse(Script, writer effort)
    S->>S: assess(): check_structure, _habits (code)
    S->>L: judge x judge_runs (+tie-break) (ScoreCard)
    S->>L: verify_claims (ClaimVerification)
    S->>L: curiosity_audit (RetentionAudit)
    S->>L: review_packaging (PackagingReview, cached by title+thumb)
    S->>DB: add_script_version("first draft")
    loop until approved / failure / no fixes / budget / patience
        S->>S: revision_plan (blocking first), saved as _review/revision_plan_n.json
        S->>W: revise_sections(fixes)
        W->>L: parse(SectionRewrites)
        S->>S: assess(candidate) (earlier judgement reused for an identical script), then compare(new, best): never a lower score
        S->>DB: add_script_version("rewrite n", kept, why)
    end
    S->>DB: update(script, score, score_card+loop)
    S->>F: script_review.md, _review/script_log.jsonl
    S->>DB: set_status(SCRIPT_READY | SCRIPT_NEEDS_REVIEW | EVALUATION_FAILED)
```

Data: brief + research text → `Script` (sections → lines with `id`, narration, visual, label, pace, pause_after;
title, thumbnail_text, sources, pronunciations). Line ids are assigned in code (`script.ensure_ids`, `carry_ids`).

`improve <id>` re-enters with `start=` the current script (status must be pre-approval). `title <id> "..."` locks a
title in `idea.chosen_title`, which `script.lock_title` re-applies after every rewrite.

## W5. Produce (`SCRIPT_APPROVED` → `READY_FOR_REVIEW` / `QA_FAILED` / `CLIPS_NEEDED`)

`pipeline.produce(cfg, db, llm, video)`; reuse rules are in
[ARCHITECTURE.md § Produce](../../ARCHITECTURE.md#produce-from-an-approved-script-to-a-checked-video).

1. `script.ensure_ids`; `realign.run(d, script)` renumbers per-line files if ids moved.
2. Narration: reused when `timings.script_sha == voice_hash(script)` and `voice.mp3` exists; else
   `voice.synthesize` (Kokoro per line, sections concatenated, intro chime after the Spark) → `db.update(timings)`;
   `niche.record_pace` stores measured words/minute in `media/narration_pace.json`.
3. `captions.write_srt` → `captions.srt`.
4. Once per script: `script.literal_visuals`; `graphics.plan` → `graphics.json`.
5. `visual_plan.check_new_clips` (**Gate 2**): each new `ai_clips/line_NNN.mp4` → 6-frame contact sheet → Claude
   (`ClipCheck`) → code decision; a reject moves to `ai_clips/rejected/` (and, in the working tree, marks the credit
   ledger).
6. Footage rounds (`review.max_rounds`, 4): `render.storyboard` (shots ≤ 5 s) → `assets.make_shots` (stock search
   plan, tag + preview vetting, downloads to `media/_stock`, AI clips and graphics take priority, labels drawn) →
   up to 2× `script.revisualize` for uncovered lines → `review.footage` (contact sheets to Claude) →
   `review.settle` → swap rejected stock (`review_exclude.json`) and loop.
7. Lines still without relevant footage → `visual_plan.request_clips` (scene cards; diagram lines and lines whose point
   no clip shows → explainer cards via `graphics.add`; **Gate 1** relevance and renderability review, up to 2
   repairs; planner and reviewer both see `visuals.render_risks`; each card has a `lighting` line and the review
   scores `visibility`) → `ai_clips/NEEDED.md` + `prompts.json` →
   **`CLIPS_NEEDED`**, return. Gate 2 (`check_new_clips`) passes a finished clip at `visuals.min_clip_relevance`,
   checks a passed clip again when its line's narration has changed (`_review/clips_passed_for.json`), and rejects a
   clip whose measured brightness is under `visuals.min_clip_brightness`.
8. First time only: `judge(planned)` before rendering: `package()` (title plan, hashtags, metadata, thumbnail plan,
   thumbnails, A/B pairs, `review.thumbnails`, up to 3 rounds) → `review.checklist` → `virality.score` (3 judges,
   majority) → packaging redo if weak → `virality.gates`. Fail beyond `pre_render_margin` → `revise_or_fail` →
   `QA_FAILED` (nothing rendered).
9. `publishing.mark_render("rendering")` → `render.render` (per-shot clips in parallel, the intro dipped in and out,
   `cta.apply` draws the call-to-action badge on the clips it spans (`_review/cta.json`), concat, music ducked, loudnorm) → `mark_render("done")` → `qa.check` → `review.final_frames` → `review.settle` (footage already passed for its line
   is never excluded on a re-judgment; `make_shots` also keeps each line's approved clip); more rejects → another round.
10. `judge(report, rendered=True)` → `virality.score` uses `evidence.collect` (frames, black/frozen scan, loudness,
    whisper transcript vs script and captions) → gates. Writes `checklist.md`, `virality.md`; stores
    `metadata.checklist`, `metadata.virality`; clears any old approval.
11. All pass → `shorts.make` (failures only noted) → **`READY_FOR_REVIEW`**; else `revise_or_fail` → **`QA_FAILED`**.

```mermaid
sequenceDiagram
    participant P as pipeline.produce
    participant V as voice/captions
    participant A as assets/graphics
    participant VP as visual_plan
    participant R as review
    participant VI as virality+evidence
    participant RE as render/qa
    participant DB as db.DB
    P->>P: ensure_ids, realign.run
    P->>V: synthesize (unless voice_hash unchanged)
    V-->>P: timings
    P->>DB: update(timings)
    P->>VP: check_new_clips (Gate 2)
    loop footage rounds (≤ review.max_rounds)
        P->>A: storyboard + make_shots
        P->>R: footage review (contact sheets)
        alt lines need AI clips
            P->>VP: request_clips (scene cards, Gate 1)
            P->>DB: set_status(CLIPS_NEEDED)
        end
        opt first pass
            P->>VI: package + checklist + score + gates (planned shots)
            alt below bar
                P->>DB: set_status(QA_FAILED)
            end
        end
        P->>RE: mark_render, render, qa.check, final_frames
    end
    P->>VI: checklist + score + gates on final.mp4
    alt all pass
        P->>DB: set_status(READY_FOR_REVIEW)
    else
        P->>DB: set_status(QA_FAILED)
    end
```

Recovery: `retry <id>` moves `QA_FAILED` back to `SCRIPT_APPROVED`. `virality <id>` (`virality.rescore`) re-evaluates
the existing render without changing status and keeps the last 20 evaluations in `metadata.virality_history`.

## W6. Final approval (`READY_FOR_REVIEW` → `FINAL_APPROVED`)

`approve <id> [--title N] [--thumb N]`: the CLI stores `chosen_title`/`chosen_thumbnail`, then
`approvals.approve` → `publishing.record_approval`: refuses (live) unless `decide(stored, gates,
ignore_approval=True)` is `APPROVED` for the render on disk, the choices are valid, and the render record is current.
Stores `metadata.approval = {by, at, render_id, fingerprint(render, captions, title, thumbnail, description, tags,
Short, upload settings)}`.

## W7. Upload (`FINAL_APPROVED` → `SCHEDULED`)

```mermaid
sequenceDiagram
    participant P as pipeline.publish
    participant U as stages.upload
    participant PB as publishing
    participant YT as YouTube Data API
    participant DB as db.DB
    P->>U: upload(video, record)
    U->>PB: require_publishable (current_decision)
    PB->>PB: render id, render record, checklist version, live approval fingerprint, decide()
    alt not APPROVED
        PB-->>P: PublishBlocked
        P->>DB: set_status(READY_FOR_REVIEW, reasons)
    end
    U->>YT: videos.insert (resumable, private, publishAt, containsSyntheticMedia)
    U->>P: record(video_id, publish_at)
    P->>DB: update(metadata.upload, youtube_id)
    U->>YT: thumbnails.set
    U->>P: record(thumbnail=True)
    U->>YT: captions.insert
    U->>P: record(captions=True)
    U->>YT: playlists.list / playlists.insert (once per pillar, db/youtube_playlists.json), playlistItems.insert
    U->>P: record(playlist=id)
    P->>DB: set_status(SCHEDULED)
    opt Short exists
        P->>U: upload_short (guard again)
        U->>YT: videos.insert (Short, publishAt = video + short_delay_days)
        P->>DB: update(metadata.short.youtube_id) / note failure
    end
```

`publish_at` = next `upload.publish_hour_utc` at least 2 hours ahead. Dry run writes `upload_plan.json` and
returns `dryrun-<id>`.

## W8. Analytics (`SCHEDULED` and `PUBLISHED`, every run)

`analytics.collect(cfg, db, llm)` (live only): for each uploaded video (`db.UPLOADED`) with a `youtube_id` and
`publish_at`: while `SCHEDULED`, `actual_publish` checks once a run (Data API `videos.list`, 1 unit) whether YouTube
shows it public; still private → nothing is measured; public → `PUBLISHED` (and `publish_at` corrected when it went
out more than 5 minutes off schedule). Skipped while the Data API quota is used up (`quota.py`). For each snapshot in `SNAPSHOTS` (6h, 24h, 48h, 7d, 28d) that is due and missing →
`fetch` (Analytics `reports.query` totals, impressions/CTR, traffic sources, retention and relative retention;
Data API live counts) → `db.save_metrics`. After new snapshots → `analytics.review` → `performance.md`; at 7d/28d
with an LLM, `Lessons` appended to `docs/LESSONS.md`.

Related commands: `performance <id>` (collect + review), `diagnose` (funnel stages from the latest snapshot and
Studio numbers), `studio <id> --impressions --ctr` (stores `metadata.studio`), `report` (median comparison, pillars,
rubric correlation).

## W9. Telegram approvals

`approvals.notify` sends a message with `a:<id>` / `r:<id>` buttons. `approvals.poll` (start of each `run`) reads
`getUpdates` from the offset in `db/telegram_offset.txt`, ignores any chat other than `TELEGRAM_CHAT_ID`, calls
`approve`/`reject`, answers the callback, saves the new offset.

## W10. Other commands

| Command | Path | Writes |
|---|---|---|
| `status` | `db.all()`, `db.WAITING` | nothing |
| `show <id>` | `db.get`, `db.events` | nothing |
| `research <id>` | `research.ensure(force=True)` | research files, note |
| `retry <id>` | QA_FAILED → SCRIPT_APPROVED, else a note (ends a failure streak) | events |
| `credits <id> [--line --credits --outcome --note]` | `flow_credits.record/report` | `_review/flow_credits.json` |
| `prompts <id> --file F` | `visual_plan.read_prompt_file` → `check_prompts` (Gate 1 review, repairs via `plan_prompts(reuse=False)`) → `checked_report` | `ai_clips/CHECKED_PROMPTS.md` (older one to `_review/`), `ai_clips/prompts.json`, `_review/scene_cards.json`, `_review/visual_log.jsonl` (`prompt_file` rows), note |
| `auth-youtube` | `youtube_auth.credentials(interactive=True)` | `config/token.json` |

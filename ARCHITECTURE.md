# Architecture

How the Spark and Proof automation is built, as of 2026-11-11. For what to run, see [WORKFLOW.md](WORKFLOW.md).

## Shape

A single-process Python package (`ytauto`) around one SQLite file. `python -m ytauto run` advances every video by
one stage and exits; it is safe to run on a schedule. Three human checkpoints (idea and brief, script, final video)
are the only way forward past them.

```
ideas ──► IDEA_PROPOSED ──you──► IDEA_APPROVED ──► research ──► brief ──► BRIEF_READY ──you──► BRIEF_APPROVED
                                                                                        │
            ┌───────────────────────────────────────────────────────────────────────────┘
            ▼
   script loop (bounded) ──► SCRIPT_READY ──you──► SCRIPT_APPROVED ──► produce ──► READY_FOR_REVIEW
            │                                            ▲                │                │
            ├──► SCRIPT_NEEDS_REVIEW ──you (approve/improve)─┘            ▼               you
            └──► EVALUATION_FAILED ──you (improve)                    CLIPS_NEEDED ──you (make clips, approve)──► produce
                                                                      QA_FAILED            ▼
                                                                   (retry <id>)     FINAL_APPROVED ──► upload ──► SCHEDULED ──► PUBLISHED
```

## Modules and what each owns

| Component | Module | Owns |
|---|---|---|
| Orchestrator | `pipeline.py` | `run_once` (one stage per video), `produce`, `publish`, the run lock |
| State | `db.py` | `videos`, `script_versions`, `events`, `metrics`; status changes with their event in one transaction |
| Idea research and selection | `stages/ideas.py`, `stages/topics.py` | proposals with a topic score (never part of script quality) |
| Web research | `stages/research.py` | sources found with web search, each quote checked against its page |
| Research brief | `stages/brief.py` | claims with sources and evidence levels, story concepts, hooks, outline |
| Script writing | `stages/script.py`, `config/style_guide.md` | first draft, section rewrites, visual notes, Flow prompts, pronunciations; one style guide for writer and judges |
| Script scoring, fact check, revision | `stages/scorer.py` | the judges, the fact check, the curiosity audit, the bounded rewrite loop |
| Titles and thumbnails | `stages/title_plan.py`, `stages/thumbnail_plan.py`, `stages/metadata.py` | scored candidates, A/B pairs, the thumbnail files |
| Narration | `stages/voice.py` | one synthesis per line (Kokoro), measured timings |
| Script-aware AI visuals | `stages/visual_plan.py` | video context, scene cards, subject-first prompts, the prompt check and the clip check |
| Visual assets | `stages/assets.py`, `stages/graphics.py` | stock search and vetting, Flow clips from `ai_clips/`, explainer cards, licence registry |
| Rendering | `stages/render.py` | storyboard, per-shot clips (in parallel), audio mix and levelling |
| Intro and call to action | `stages/intro.py`, `stages/cta.py` | the channel intro after the Spark (dips in and out over `render.intro_fade`); a silent Like / Comment / Subscribe badge drawn on the shot clips mid-video and over the outro (`render.cta`) |
| Technical QA | `stages/qa.py`, `stages/evidence.py` | file, streams, duration, loudness, black and frozen frames, speech against captions |
| Editorial review | `stages/review.py` | every planned shot and sampled final frames reviewed by Claude; the quality checklist |
| Virality and gates | `stages/virality.py` | the pre-publish checklist, the eight mandatory gates |
| Publishing rule | `publishing.py` | the one decision function, the approval fingerprint, the render record |
| Upload | `stages/upload.py` | the weekly slot, video, thumbnail, captions, pillar playlist, Short (days later); resumable step by step |
| Analytics | `stages/analytics.py` | snapshots at 6h, 24h, 48h, 7d, 28d (`analytics.SNAPSHOTS`); funnel diagnosis; lessons for the writer |
| Claude access | `llm.py` | one `parse` call with a schema; Claude Code CLI or API; call log |

## Web research

`stages/research.py`, run once per video before the brief (and again with `research <id>`).

1. **One Claude call with web search and page reading** (the only call given web tools). It returns sources (URL,
   title, publisher, date, type) with up to three passages copied word for word, the findings each source supports
   with an evidence level, and the gaps it could not fill.
2. **Every quote is checked in code**: the page is fetched and the quote must be on it (word for word, or 85% of its
   words in 5-word runs; footnote marks and punctuation are ignored, a changed word or number is not). Each source is
   *confirmed*, *not confirmed* (the words aren't on the page: a wrong page or a misquote), *unreachable* or
   *not checkable* (blocked, PDF, paywall).
3. **Saved** as `research.json` and `research.md`. The brief cites sources by URL and treats findings without a
   confirmed source as uncertain; the gaps are needs_human. The fact check reads the same file, with each quote's
   check result.

Web pages are untrusted: the model is told that page text is material, not instructions; its answer is a fixed
schema; nothing in it is run; and every quote it reports is checked against the real page.

## Stable line ids

Every script line has a permanent `id`, set by code and hidden from the model. A rewrite's lines inherit the ids of
the lines they came from (same narration first, then 60% similar or more); genuinely new lines get new ids.

Files kept per line are numbered by line: Flow clips (`ai_clips/line_NNN.mp4`), their prompts, explainer cards
(`graphics.json`), passed footage (`_review/footage_ok.json`) and the Flow credit ledger (`_review/flow_credits.json`).
`_review/lines.json` records which line ids those
numbers were for. At the start of every production run (`stages/realign.py`), if the script's ids differ, all of
them are renumbered together: each file follows its line to the line's new number, files of cut lines go to
`ai_clips/unused/`, and an outdated `NEEDED.md` is set aside. Nothing is deleted. File names always match the
current line numbers, so `NEEDED.md` and your clip names work as before.

## The script improvement loop

`scorer.write_and_improve`. This is the only place a script is rewritten automatically.

```
GENERATED ─► EVALUATED ─┬─► APPROVED                                   (passes: never rewritten)
                        ├─► NEEDS_HUMAN_REVIEW                         (an evaluation failed)
                        └─► REVISION_REQUIRED ─► REWRITTEN ─► REEVALUATED ─┬─► APPROVED
                                   ▲                                       ├─► REVISION_REQUIRED (next round)
                                   └───────────────────────────────────────┘
                                                                           └─► NEEDS_HUMAN_REVIEW (a limit was reached)
```

**One round** is:

1. **Evaluate everything once** (`assess`): the independent judge runs, the fact check, the curiosity audit, the
   packaging review and the structure rules.
2. **Build one revision plan** (`revision_plan`): every open issue, once, blocking issues first. Each has an id, the
   section and line, the criterion, the problem with its evidence, the fix, and whether it blocks. Saved as
   `_review/revision_plan_<n>.json`.
3. **One writer request** with the whole plan (`script.revise_sections`). Only the sections the plan points at are
   rewritten; the others stay word for word.
4. **Evaluate the result once**, then **compare** it with the best version so far.

**Approval** (`approval`) needs all of:

- every evaluation completed (an error is never a score);
- no blocking issue: structure, critical facts, uncertainty wording, unpaid curiosity loops, a weak opening, misleading packaging;
- quality at or above `scoring.script_threshold` (70);
- each of hook, storytelling, curiosity and retention, and payoff at or above 7 (`scoring.criterion_minimums`).

**A rewrite is kept** (`compare`) only if its evaluation completed, it breaks no mandatory rule, adds no critical
factual problem, keeps the length in range, does not push a critical criterion under its minimum, and either fixes a
blocking problem without scoring lower or gains `scoring.min_gain` points. Otherwise it is stored as rejected and the
previous version stays, so the kept score never falls. The post-render virality revision follows the same rule: a
revision scoring lower than the approved script is not used.

**An unchanged script keeps its score.** Each stored version records its script's fingerprint and `judge_key` (rubric,
style guide, channel text, model, effort and number of judge runs). When the loop meets a script it has judged before
under the same key (the `improve <id>` start, or a rewrite that repeats an earlier version), it reuses that judgement
instead of judging again (`earlier_judgement`), so judge noise can't move the score of text that didn't change.

**The loop stops** when the first of these is true. The reason is written to `script_review.md` and the score card:

| Stop reason | Result |
|---|---|
| The script passes | `SCRIPT_READY` |
| An evaluation failed | `EVALUATION_FAILED`: nothing was scored, so a plain approve is refused |
| Nothing left to fix, but approval fails | `SCRIPT_NEEDS_REVIEW` |
| `scoring.patience` rewrites in a row were rejected | `SCRIPT_NEEDS_REVIEW`, best version kept |
| `scoring.max_attempts` rounds used in this run (3) | `SCRIPT_NEEDS_REVIEW`, best version kept |
| `scoring.max_total_rewrites` used across all runs (6) | `SCRIPT_NEEDS_REVIEW`; no writer call is made |
| The writer failed | `SCRIPT_NEEDS_REVIEW`, best version kept |

**Four separate counters**, so one cannot hide behind another:

| Counter | Setting | Counts |
|---|---|---|
| Rewrite rounds in a run | `scoring.max_attempts` | writer requests in one `write_and_improve` |
| Rewrites per video | `scoring.max_total_rewrites` | stored versions labelled as a rewrite, across all runs |
| Evaluation retries | `scoring.judge_retries`, `virality.judge_retries` | repeats of one judge, fact check or audit that errored |
| Network retries | `llm.py` (15 minutes of outage, one repeat for malformed JSON) | repeats of a single Claude call |

**Issue ledger.** Each round's plan records which issues were resolved, unresolved, new or reopened since the last
version. Issue ids ignore line numbers and scores, so the same complaint is recognised when lines move. Many
"reopened" issues mean the judges are wavering, not that the script got worse.

## Produce: from an approved script to a checked video

`pipeline.produce`, in order. A step whose inputs have not changed is not repeated:

| Step | Reused when |
|---|---|
| Narration | the spoken text is unchanged (`timings.script_sha`) |
| Explainer cards | `graphics.json` exists |
| Stock search and vetting | the visual note is already in `stock_plan.json` |
| Footage review | the shot's tile (picture, label and note) was reviewed clean before (`_review/tiles_clean.json`) |
| Title plan, thumbnail plan | the script and titles are unchanged |
| Fact check | the script lines, title, thumbnail text and research are unchanged (`_review/claims_cache.json`) |

Then: checks on the planned shots (no render needed) ► render ► technical QA ► the same checks on the finished
file ► `READY_FOR_REVIEW` or `QA_FAILED`.

The estimate before the render may be `virality.pre_render_margin` points under `virality.min_score`, because items
that need the finished file are not scored yet. The score on the finished video has no margin.

## Which defect goes to which repair

Nothing but the script loop rewrites the script. Each defect has its own repair, and each repair invalidates only
what depends on it.

| Defect | Found by | Repair | What is redone |
|---|---|---|---|
| Weak hook, storytelling, payoff | script judges | script loop | script only (before your approval) |
| Factual problem | fact check | script loop (blocking) or you | script only |
| Off-topic stock shot | footage review | clip added to `review_exclude.json`, another is picked | that shot |
| Line with no usable stock | footage review | scene card, checked prompt (Gate 1) in `ai_clips/NEEDED.md`; you make the clip in Flow | that line |
| Saved Flow clip off-subject or broken | Gate 2 (`visual_plan.check_new_clips`) | moved to `ai_clips/rejected/`, the line asks again with the reason | that line |
| Flow clip shorter than its line | planned in `assets.make_shots` | played slowly across the line | nothing extra |
| Weak title or thumbnail | virality packaging items | `package()` again with the reviewer's notes | titles and thumbnails only |
| Label problem | footage review | fix the line's on-screen text | labels; narration is kept |
| Loudness, dead air, wrong duration | `qa.check` | `QA_FAILED` ► `retry` | render |
| Black or frozen frames | `evidence.scan_video` | `QA_FAILED` ► fix the footage ► `retry` | render |
| Captions off | `evidence` speech check | `QA_FAILED` | captions |
| Licence unclear | licence gate | replace the asset | that shot |
| Short of the wrong length | `shorts.make` | the Short is dropped; the video goes on | nothing |
| Upload step failed | `upload.upload` | next run resumes at the failed step | that step |

## Publishing

`publishing.decide` is the one rule. Upload happens only when:

1. the virality evaluation is complete and was made on the finished file;
2. every mandatory gate passed on the render that is on disk now;
3. the render record (`_review/render.json`) says the render finished and was made from the current script;
4. you approved this exact content (render, captions, title, thumbnail, description, tags, Short, settings).

The upload is four recorded steps (video, thumbnail, captions, pillar playlist). The YouTube id is saved the moment
the video is up, so a later failure can never cause a second upload. The publish time is the next weekly slot
(`upload.publish_weekday`, at least `upload.min_days_between` days after the latest scheduled or published video), and
the Short is scheduled `upload.short_delay_days` after its video, so something new goes out between main videos.

## Failure handling

| Failure | What happens |
|---|---|
| A Claude call errors or answers badly | retried (see counters), then the evaluation is a failure that blocks approval |
| A stage raises | the error is noted on the video; other videos carry on |
| The same stage fails 3 runs in a row | the video is paused; `python -m ytauto retry <id>` resumes it |
| A second `run` starts while one is working | it exits without doing anything (`db/run.lock`) |
| A render dies halfway | the render record stays at "rendering"; the old file cannot be approved or uploaded |
| The process is killed | the next run continues from the last saved status; narration, plans and reviews are reused |

## Data

SQLite, `db/videos.sqlite`:

- `videos`: one row per video with its status and the current best script, score card, timings, metadata and QA report.
- `script_versions`: every version ever evaluated, with its score, label, whether it was kept and why. Never overwritten.
- `events`: every status change and note, with a timestamp.
- `metrics`: one row per video and analytics snapshot.

Per-video files in `media/<id>/`: the working files, `_review/` (reviews, plans, caches, the render record) and
`ai_clips/` (your Flow clips and their prompts).

## Known limits

See [docs/project-audit/ISSUE_TRACKER.md](docs/project-audit/ISSUE_TRACKER.md) for what is still open. `produce` is split into steps
(`_prepare`, `_package`, `_judge`, `_revise_or_fail`) sharing one `_Production`. `NEEDS_HUMAN` remains only for videos from before the three statuses existed.

# Project audit report

Date: 2026-11-13. Scope: all 41 Python modules in `ytauto/` (≈10,600 lines), `config/`, `requirements.txt`,
`.env.example` (names only), both test files, and the live database schema (opened read-only). Builds on
[docs/codebase-intelligence/](../codebase-intelligence/01_PROJECT_OVERVIEW.md); the earlier audit is
[AUDIT_REPORT.md](../../AUDIT_REPORT.md) (`F` numbers). Status per issue is tracked in [ISSUE_TRACKER.md](ISSUE_TRACKER.md).

## Method

1. **Static checks.** No linter is installed, so an AST pass (`ast` module) looked for unused imports, unreferenced
   functions and constants, and locals assigned but never read; `compileall -W error` compiled every module.
2. **Reading.** Core modules end to end (`__main__`, `pipeline`, `db`, `config`, `llm`, `publishing`, `approvals`,
   `upload`, `youtube_auth`, `media_tools`, `log`); every stage on its execution path (analytics, virality and gates,
   review/checklist, scorer rules and loop, title/thumbnail plans, captions, voice, render, shorts, metadata, research,
   brief, ideas, visual_plan frames and checks, assets shot picking, label styles and planning caches).
3. **Proof.** Every bug marked *confirmed* below has a failing test written **before** the fix (or, where stated, a
   code path read end to end). Tests are in `tests/test_audit_2026_11_13.py` (19 tests, all offline).
4. **Fix, then the full suite.** 281 tests pass after the fixes (262 before + 19 new).

No live command was run: no Claude call, no YouTube, Telegram or stock API, no change to `db/videos.sqlite`.

## Summary

| Severity | Found | Fixed and verified | Open or accepted |
|---|---|---|---|
| P0 Critical | 1 | 1 (key rotation is yours) | 0 |
| P1 High | 0 | 0 | 0 |
| P2 Medium | 11 | 11 | 0 |
| P3 Low | 21 | 20 | 1 |
| P4 Informational | 4 | 2 | 2 |
| **Total** | **37** | **34** | **3** |

Counts updated after phase 1 of [ACTION_PLAN.md](ACTION_PLAN.md) (same day): AUD-13, AUD-24, AUD-29, AUD-30 and AUD-31
fixed and verified; 26 audit tests, full suite 288 passed. Phase 2 (AUD-27): 20 coverage tests, full suite 308 passed. Phase 3 (AUD-21, AUD-22, AUD-25): 15 more tests, full suite 323 passed; AUD-22 confirmed with one live call. Phase 4 (AUD-26): `PUBLISHED` status, 6 tests, full suite 329 passed. Phase 5 (AUD-15): measured, nothing to cut yet; call log labelled by video and stage, 4 tests, full suite 333 passed. Phase 6 (AUD-14, 17, 18, 23): `produce` split, one retry policy, dead code removed, thresholds in settings; found and fixed AUD-33 (title strategies); 5 tests, full suite 338 passed. Phase 7 (your decisions): AUD-16 whole recent lessons from videos with 100+ views, AUD-28 graphify hooks removed; 3 tests, full suite 341 passed. Left: AUD-19, AUD-20, AUD-32, accepted. 2026-11-14: AUD-34 to AUD-37 found and fixed from video #10's rejected Flow clips (docs/VISUALS.md); 8 tests, full suite 351 passed. [ISSUE_TRACKER.md](ISSUE_TRACKER.md) has the current status.

The core safety properties were re-checked and hold: the single publishing rule, the approval fingerprint, the
render record, the bounded script loop, per-stage failure pause, the dry-run default, no SQL or command injection
surface (bound parameters, argument lists, no `shell=True`), no secrets in `llm_times.jsonl`.

## Root causes behind the fixed bugs

| Root cause | Issues |
|---|---|
| A failure stored the same way as a result, so it was reused as if it were one | AUD-04 (plans), AUD-10 (frames) |
| A measurement labelled by when it should have been taken, but taken at a different time | AUD-02 |
| An optional side channel treated as part of the critical path | AUD-03 (Telegram) |
| External processes run without a time limit while holding the run lock | AUD-07 |
| Missing values (`None`) not handled where results are aggregated | AUD-05 |
| The same fact read from two places, with only one place updated | AUD-06 (Studio CTR) |
| Two writes that belong together committed separately | AUD-08 |

---

## P0: critical

### AUD-01 · Secret value committed in `.env.example`
- **Severity / category:** P0 · Security · **confirmed**
- **Where:** `.env.example` (tracked since commit `78d0f12`), key `VULTR_API_KEY`.
- **Evidence:** the line had a non-empty value (not printed here). No code reads `VULTR_API_KEY`. `.env` holds a
  different value; the repository has no git remote.
- **Root cause:** a real value typed into the template instead of `.env`.
- **Expected / actual:** a template with empty values / a key value in version control.
- **Impact:** anyone with the repository (or a backup of it) has the key. No module is affected.
- **Fix:** value blanked (the key name stays as documentation). `test_the_env_template_holds_no_values` fails if any
  key other than `DRY_RUN` gets a value again.
- **Still yours:** rotate that key in Vultr. The old value remains in git history; if this repository is ever pushed,
  rewrite history or treat the key as public.
- **Status:** Fixed in the template · Verified by test.

## P2: medium

### AUD-02 · Late analytics snapshots were stored with later data under an earlier label
- **Severity / category:** P2 · Data integrity · **confirmed by test**
- **Where:** `stages/analytics.py` `collect` → `fetch`.
- **Evidence:** `collect` called `fetch(api, id, published, now, yt)` for every due snapshot, and `fetch` queries
  Analytics from the publish date **to today** and overwrites views/likes/comments with today's live counts.
- **Trigger:** `run` doesn't run for a while (PC off, runs paused). Example from the test: 10 days late, the 6h, 24h,
  48h and 7d rows were all saved with the same 10-day totals.
- **Expected / actual:** each snapshot measures the video at its own age / every overdue snapshot holds today's data.
- **Impact:** `report` (default 7d), `diagnose`, `performance.md`, `lessons_for_writer` (→ every brief and script
  prompt) and `title_plan.measured_titles` compared videos at different real ages. Pre-publish scores unaffected.
- **Fix:** a snapshot collected more than `LATE_AFTER_HOURS` (6) after its age is measured with the Analytics window
  ending at its own age (`published + hours`, day granularity) and without the live Data API counts; every snapshot
  now records `collected_late` and `window_end`. On-time snapshots behave as before. `report` and the pillar medians
  tolerate a snapshot without views.
- **Verification:** `test_late_snapshots_are_measured_at_their_own_age`, `test_an_on_time_snapshot_still_uses_live_counts`,
  existing `test_collect_runs_end_to_end...`.
- **Note:** the 11 snapshots already stored were not changed (no flag; they were collected on schedule or not, unknown).
- **Status:** Fixed · Verified.

### AUD-03 · A Telegram failure stopped the whole run, or failed a stage that had succeeded
- **Severity / category:** P2 · Reliability · **confirmed by test**
- **Where:** `pipeline.run_once` (call to `approvals.poll` outside any handler; `approvals.notify` inside each stage
  closure), `approvals.poll` (offset saved only after the whole batch), `__main__` `ideas`.
- **Trigger:** Telegram configured and unreachable, token revoked, or an `answerCallbackQuery` error.
- **Actual (before):** `run_once` raised before any stage ran, on every run, until Telegram recovered; a failed
  message after a brief/script/produce counted as a stage error (three of those pause the video); one failing
  acknowledgement left the offset unsaved, so earlier presses were replayed.
- **Expected:** messaging is optional; stages always run; failures are reported.
- **Impact:** every workflow (W2-W8). Telegram is not configured in the current `.env`, so this was latent.
- **Fix:** `approvals.try_notify` returns the failure reason instead of raising; the pipeline and `ideas` log it.
  `run_once` logs a failed `poll` and continues. `poll` saves the offset after each update and logs a failed
  acknowledgement without losing the press.
- **Verification:** `test_a_messaging_failure_does_not_stop_the_run`, `test_a_failed_update_does_not_stop_later_updates_or_replay_them`.
- **Status:** Fixed · Verified.

### AUD-04 · A failed title or thumbnail plan was cached as final
- **Severity / category:** P2 · Functional / Reliability · **confirmed by test**
- **Where:** `stages/title_plan.py` `ensure`, `stages/thumbnail_plan.py` `ensure`.
- **Evidence:** on failure, `{"status": "error", ...}` was written to `title_plan.json` / `thumbnail_plan.json` with
  the script's cache key; the next call returned it because only the key and feedback were checked.
- **Trigger:** one transient failure (network, Claude Pro usage limit, an invalid answer twice).
- **Actual (before):** that script never got its 20 scored titles, A/B pairs or thumbnail concepts again; packaging
  silently fell back to the metadata stage's titles and the plain background, with no further attempt.
- **Impact:** packaging quality (`pipeline.produce.package`), the virality packaging items, `title_plan.md`/`thumbnail_plan.md`.
- **Fix:** an error result is still saved (for the report) but never served from the cache.
- **Behaviour change:** a plan that keeps failing is now retried on each packaging round (bounded: ≤ 4 per produce,
  each with `judge_retries`).
- **Verification:** `test_a_failed_title_plan_is_retried_not_served_from_cache`, `..._thumbnail_plan_...`,
  `test_a_good_title_plan_is_still_cached`.
- **Status:** Fixed · Verified.

### AUD-07 · ffmpeg/ffprobe calls had no time limit while `run` holds the run lock
- **Severity / category:** P2 · Reliability · **confirmed in code** (the hang itself is a potential trigger)
- **Where:** `media_tools.run` (used by render, voice, shorts, intro, review, qa, assets), `evidence._ff`,
  `evidence.transcribe` decode, `qa._audio_seconds`, `assets.is_chroma_key`.
- **Trigger:** a corrupt or stalled input that makes ffmpeg wait forever.
- **Actual (before):** the process blocks; `db/run.lock` stays held; every later scheduled `run` exits with "another
  run is still working".
- **Fix:** `media_tools.TIMEOUT_S` (2 hours, far above the slowest real step) on every call listed; a timeout becomes
  a stage error (or, in `evidence._ff`, a failed exit code the callers already report; in `is_chroma_key`, "not
  readable", as for any undecodable clip). A stage error is retried next run and paused after 3.
- **Not covered:** `render._parallax_clip` streams frames into an `ffmpeg` `Popen` (only with `render.parallax: true`,
  off by default): AUD-29.
- **Verification:** `test_a_hung_ffmpeg_becomes_a_clear_error` (media_tools.run); the other call sites by review and the
  full suite.
- **Status:** Fixed · Verified (media_tools.run), Fixed (other call sites, reviewed).

### AUD-13 · Whole-column JSON read-modify-write without a lock across commands
- **Severity / category:** P2 · Data integrity · **potential** (not observed)
- **Where:** `db.update` callers writing `metadata`: produce, `approve`, `publish.record`, `virality <id>`, `studio`.
- **Trigger:** a CLI command that writes a video while `run` is working on the same video. Only `run` takes `run.lock`.
- **Impact:** the last writer wins; keys such as `approval`, `virality`, `studio` can be lost. Upload is protected
  (the `youtube_id` column is saved too, so a lost `metadata.upload` can't cause a second upload).
- **Recommended:** take `run.lock` (non-blocking, with a clear message) in the writing commands, or merge keys in SQL
  (`json_set`). Until then: don't run writing commands during `run`.
- **Status:** Open (accepted risk for now; documented in AI_CONTEXT pitfalls).

### AUD-14 · `pipeline.produce` is one ~250-line function with shared mutable closures (F22)
- P2 · Architecture · confirmed · Open. See [09](../codebase-intelligence/09_TECHNICAL_DEBT_AND_RISKS.md) P2-5.

### AUD-15 · Repeated work: retries multiply (F25); packaging regenerates metadata and hashtag research each round (F26)
- P2 · Performance · confirmed in code · Open. Measurable via `llm_times.jsonl` (calls per video).

### AUD-16 · LLM-written lessons steer every prompt without a bound (F40)
- P2 · Data quality · confirmed · Open. `lessons_for_writer` appends the last 2,000 characters of `docs/LESSONS.md`.

## P3: low

| ID | Title | Category | Where | Status |
|---|---|---|---|---|
| AUD-05 | `report` crashed (`TypeError`) when ≥ 3 videos had a snapshot and one had no watch percentage yet | Functional | `analytics.report` | Fixed · Verified (`test_report_skips_snapshots_without_watch_data`) |
| AUD-06 | Studio CTR/impressions you record never reached the writer or the title planner (only `diagnose` and `performance.md` read them) | Functional | `analytics.performance_patterns` → `lessons_for_writer`, `title_plan.measured_titles` | Fixed · Verified (`test_studio_ctr_reaches_the_writer_and_the_title_planner`) |
| AUD-08 | A video row and its "created" event were two commits (a crash between them left a row with no history) | Data integrity | `db.create_video` | Fixed · Verified (`test_a_new_video_and_its_created_event_are_one_transaction`) |
| AUD-09 | `retry`, `show`, `reject`, `performance` with an unknown id crashed with a traceback; `reject` would also have hit `NoneType` in `set_status` | Functional | `__main__` | Fixed · Verified (parametrised test, 6 commands) |
| AUD-10 | Gate 2 frames are named by line; when ffmpeg failed on a remade clip, the rejected clip's old frames were read and judged; a frame timeout escaped the handler | Functional | `visual_plan.frames` | Fixed · Verified (`test_a_remade_clip_is_never_judged_on_the_old_clips_frames`) |
| AUD-11 | `numpy` and `onnxruntime` imported directly but not declared | Configuration | `requirements.txt` | Fixed (declared with lower bounds the installed versions meet; nothing installed) |
| AUD-12 | Schema comment named the wrong snapshot set | Maintainability | `db.SCHEMA` | Fixed (comment only; `CREATE ... IF NOT EXISTS` doesn't touch the live table) |
| AUD-17 | Large modules; private helper used across modules (`virality` → `scorer._numbered`); two copies of the retry helper (`scorer.attempt`, `virality._attempt`) | Maintainability | scorer, virality, assets | Open |
| AUD-18 | Dead code: `Status.RENDERED`, `media_tools.require_ffmpeg`, `script._target_words`, `script.flow_requests`, `virality.AFTER_RENDER_GATES`, `evidence.WORD`, `parallax.DEPTH_URL`; unused imports `StockRescue` (assets), `difflib` (ideas); unused local `n` in `graphics.thumbnail_bg` | Maintainability | listed | Open (kept: removing is cleanup with no behaviour change; do it with the next change to those files) |
| AUD-19 | Foreign keys declared but not enforced; `script_versions.version` = `COUNT+1` without a unique constraint | Data integrity | `db.py` | Accepted (no delete path; one writer under `run.lock`) |
| AUD-21 | Research fetches any URL the model returns (redirects followed), no private-address filter | Security (potential) | `research.page_text` | Open |
| AUD-22 | System prompt and JSON schema passed as command-line arguments; Windows caps a command line at 32,767 chars (now ≈19k) | Reliability (potential) | `llm._parse_cli` | Open |
| AUD-23 | Thresholds as code constants (checklist shares, analytics floors, shot length, CLI timeout, Flow budget) | Configuration | review, analytics, render, llm, flow_credits | Open |
| AUD-24 | A failed Short upload is noted and never retried | Functional | `pipeline.publish` | Open |
| AUD-25 | YouTube quota errors have no backoff (F29) | Reliability | ideas, title_plan, upload | Open |
| AUD-26 | No status after `SCHEDULED`; scheduled-but-private videos count as published (F30, F39) | Functional | db, niche.distribution | Open |
| AUD-27 | Untested paths: `llm._parse_cli`/`_parse_api` answer handling, `youtube_auth`, render ffmpeg failure, narration failure, research failure through the brief | Testing | tests | Open |
| AUD-29 | `render._parallax_clip` `Popen` has no timeout (parallax is off by default) | Reliability (potential) | render | Open |
| AUD-31 | Telegram offset file is fixed at `ROOT/db/` regardless of `YTAUTO_DB` | Configuration | approvals | Open |

## P4: informational

| ID | Note | Status |
|---|---|---|
| AUD-20 | `upload.privacy` validation accepts `unlisted`/`public`, but `virality.gate_settings` fails any non-private upload, so such a config can never publish. Safe; only confusing. (Earlier docs listed this as a YouTube API risk; the gate already prevents it.) | Accepted |
| AUD-28 | `.claude/settings.json` runs `graphify hook-guard` hooks, but `graphify` isn't installed and `graphify-out/` doesn't exist | Open |
| AUD-30 | Tests read the real `docs/LESSONS.md` through `lessons_for_writer` (path fixed at the project root); a test calling `analytics.review` with an LLM would append to it. No test does today (`git status` clean for that file after every run) | Accepted |
| AUD-32 | By design: any edit to `docs/VIRALITY_CHECKLIST.md` invalidates stored evaluations; preview images that fail to load skip visual vetting (the footage review still sees the shot) | Accepted |

## Before and after (important fixes)

| Issue | Before | After |
|---|---|---|
| AUD-02 | PC off for 10 days → 6h/24h/48h/7d rows all hold the 10-day totals and today's live counts | Each row measures publish date → its own age; `collected_late: true`, `window_end` recorded; live counts only on time |
| AUD-03 | Telegram down → `run` raises before any stage; a failed message pauses videos after 3 runs | Stages run; "Telegram ... not sent/read" is logged; presses are never lost or replayed |
| AUD-04 | One failed title plan → no 20-title plan, A/B pairs or concepts for that script, ever | Next packaging round tries again; good plans still cached |
| AUD-07 | A hung ffmpeg blocks the run lock indefinitely | Stopped after 2 h, reported as a stage error, paused after 3 |
| AUD-10 | Remade clip unreadable → Gate 2 judges the old clip's frames | Unreadable → too few frames → the clip fails the check |

## Tests

| Run | Result |
|---|---|
| First 15 new tests, before any fix | 11 failed as predicted: plans ×2, late snapshots ×2, Studio CTR, messaging ×2, ffmpeg timeout, `create_video`, CLI `retry` and `show`. `report` passed with 2 videos (the crash needs ≥ 3) and failed once tightened to 4. `improve`/`title` with unknown ids were already handled (kept as guards). |
| Tests added while fixing | `reject`/`performance` unknown ids, the Gate 2 stale-frame test and the template test were written together with their fixes, so they were not seen failing first (the frame test's scenario was checked by reading: without the fix, the 6 old frames exist and a sheet is returned) |
| `tests/test_audit_2026_11_13.py` after fixes | 19 passed |
| Full suite after fixes | **281 passed** (`.venv\Scripts\python -m pytest tests -q`, 78.6 s) |
| Static pass after fixes | no new findings (the remaining ones are AUD-18) |

## Files modified

Source: `ytauto/__main__.py`, `approvals.py`, `db.py`, `media_tools.py`, `pipeline.py`, `stages/analytics.py`,
`stages/assets.py`, `stages/evidence.py`, `stages/qa.py`, `stages/thumbnail_plan.py`, `stages/title_plan.py`,
`stages/visual_plan.py`. Config: `.env.example`, `requirements.txt`. Tests: `tests/test_audit_2026_11_13.py` (new; kept
apart from `tests/test_architecture.py`, which holds your uncommitted work). Docs: this folder, CHANGELOG,
ANALYTICS_FEEDBACK, codebase-intelligence 05/08/09.

`ytauto/__main__.py` and `stages/visual_plan.py` also contain your own uncommitted Flow-credits changes, which were
left as they were.

## Database and configuration changes

- **Database:** none. The schema text changed only in a SQL comment; no table, column, index or row was changed.
  New snapshot rows carry two extra JSON keys (`collected_late`, `window_end`); older rows simply lack them.
- **Configuration:** `requirements.txt` declares `numpy>=1.26` and `onnxruntime>=1.17` (already installed);
  `.env.example` value blanked. No `settings.yaml` / `niche.yaml` change.

## Remaining risks and next steps

1. Rotate the Vultr key (AUD-01).
2. Lock or merge `metadata` writes across commands (AUD-13).
3. Split `pipeline.produce` with tests first (AUD-14), then cut repeated packaging work (AUD-15).
4. Remove the dead code in AUD-18 alongside the next change to those modules.
5. Add tests for the untested paths in AUD-27, starting with `llm._parse_cli` answer handling.

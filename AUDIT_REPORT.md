# Audit report: Spark and Proof automation

Date: 2026-11-11. Scope: the `ytauto` package (8,800 lines, 36 modules), `config/`, the SQLite store and the tests.

Each finding says whether it is **verified** (reproduced, seen in production data, or shown by a test) or a
**potential risk** (read in the code, not observed). Status is **fixed**, **mitigated** or **open**.

## How the audit was done

- Read end to end: `pipeline.py`, `db.py`, `__main__.py`, `publishing.py`, `approvals.py`, `config.py`, `llm.py`,
  `stages/upload.py`, `stages/render.py`, `stages/qa.py`, `stages/shorts.py`, `stages/voice.py`, and the script loop
  in `stages/scorer.py` and `stages/script.py`.
- Read in part (the functions on the execution path): `stages/review.py`, `stages/virality.py`, `stages/evidence.py`,
  `stages/assets.py`, `stages/graphics.py`, `stages/thumbnail_plan.py`, `stages/metadata.py`.
- Second pass, same day: `stages/ideas.py`, `stages/topics.py`, `stages/analytics.py`, `stages/title_plan.py`,
  `stages/licensing.py`, `stages/brief.py` and `niche.py`, read end to end. Findings F32 to F40 below.
- Evidence came from the production database (3 published videos, 121 events, 30 script versions) and from producing
  video #3 on 2026-11-10 and 11, which exposed most of the verified defects.

## The headline: where the "10 review rounds" came from

The script loop was already limited to 3 rewrites **per run**. What was not limited:

1. **Rewrites per video.** Each `python -m ytauto improve` and each re-entry started a fresh count. Video #3 (db id 6)
   has **20 stored script versions**, with quality scores wandering between 60.5 and 72 (F1).
2. **Footage review rounds.** `review.max_rounds` was 10, and every round sent all ~250 shots back to the reviewer (F15).
   This is the loop that looked like ten reviews of one video.
3. **Fixes for criteria that were already fine.** `improve_below` was 9, so a failing script was asked to rewrite its
   7s and 8s too (F2).
4. **Noisy scores at a hard line.** The same video scored 70, 74, 78, 80 and 83 on the virality checklist with no
   change in content, and each miss cost a full run (F17).

## Findings

### P0: critical

| # | Finding | Where | Evidence | Status |
|---|---|---|---|---|
| F7 | **A failed thumbnail or caption step made the next run upload the whole video again.** The YouTube id was saved only after all three steps. | `stages/upload.py` `upload()`, `pipeline.py` `publish()` | Verified by test (`test_a_failed_upload_step_resumes...`) | Fixed |
| F8 | **A Short was built after every check had passed and was never checked itself.** A 9 min 18 s "Short" with 52 s of sound was uploaded and scheduled to go public. | `stages/shorts.py` `make()` | Verified in production, 2026-11-11 | Fixed |

### P1: high

| # | Finding | Where | Evidence | Status |
|---|---|---|---|---|
| F1 | The rewrite limit was per run, not per video: unlimited rewrites across runs. | `scorer.write_and_improve`, CLI `improve` | Verified: 20 versions of video #3 | Fixed |
| F2 | `improve_below: 9` put publishable criteria (7 and 8) in every rewrite plan. | `scorer._criterion_fixes`, `settings.yaml` | Verified in code and config | Fixed |
| F3 | No per-criterion minimum: a script could pass at 70 with a weak hook. | `scorer.approval` | Verified by test | Fixed |
| F4 | A rewrite with a higher total was kept even if the hook collapsed (7 to 4). | `scorer.compare` | Verified: the old test asserted it | Fixed |
| F5 | A script you had approved could be rewritten automatically after the render, with no label, no regression check and no new approval. | `pipeline.revise_or_fail` | Verified in code | Fixed (off by default, guarded) |
| F6 | A writer error in the middle of the loop lost the assessed draft and left the status unchanged, so the next run started from nothing. | `scorer.write_and_improve` | Verified by test | Fixed |
| F9 | Two `run` processes could work on the same video at once (double render, double upload). | `__main__.py` `run` | Potential risk | Fixed (lock) |
| F10 | A stage that failed was retried on every run for ever, spending Claude calls each time. | `pipeline.run_once.attempt` | Verified in code | Fixed (paused after 3) |
| F11 | Nothing tied `final.mp4` to the script it was rendered from. After a failed render, the older file could be rescored and approved. | `publishing.py`, `pipeline.produce` | Potential risk (an 5 Nov render of an older script was on disk for 5 days) | Fixed |
| F12 | **Everything per line is keyed by line number**: Flow clips, their prompts, explainer cards, passed footage. Cutting a line shifts them all. On 2026-11-10 fifteen cards played under the wrong narration. | `ai_clips/line_NNN.mp4`, `graphics.json`, `footage_ok.json` | Verified in production | **Open** (see Recommendations) |
| F13 | Sign-in crashed on a revoked token instead of starting a new login. | `youtube_auth.credentials` | Verified in production | Fixed |
| F14 | The freeze check paired ffmpeg's start and end lines by position; one missing line invented freezes of up to 190 s. Real 3 to 7 s freezes existed too: Flow clips shorter than their line held their last frame. | `stages/evidence.py`, `stages/assets.py`, `stages/render.py` | Verified in production | Fixed |

### P2: medium

| # | Finding | Where | Evidence | Status |
|---|---|---|---|---|
| F15 | 10 footage rounds, each re-reviewing every shot. | `settings.yaml` `review.max_rounds`, `review.footage` | Verified | Fixed (4 rounds; unchanged clean shots are skipped) |
| F16 | The checks before the render took about 30 minutes: every Claude call ran one after another, and the fact check was repeated on every restart. | `virality.score`, `review._review_tiles`, `virality.gate_facts` | Verified: about 4 minutes after the fix | Fixed |
| F17 | Virality judge noise of about plus or minus 5 points against a hard line at 80. | `virality.score`, `pipeline.produce` | Verified: 70, 74, 78, 80, 83 | Mitigated (3 judge runs decided by majority; margin before the render only; the finished video still needs 80) |
| F18 | `settings.yaml` was not validated: a wrong type or a zero limit would surface deep in a run. | `config.get_config` | Verified in code | Fixed |
| F19 | No record of tokens, cost or duration per Claude call. | `llm.py` | Verified | Fixed (`llm_times.jsonl`) |
| F20 | A status change and its event were two commits; no indexes; no wait on a busy database. | `db.py` | Verified in code | Fixed |
| F21 | `NEEDS_HUMAN` means three different things (script below the bar, evaluation failed, Flow clips needed), and approving any of them leads to `SCRIPT_APPROVED`. | `db.Status.APPROVALS` | Verified in code | Fixed (three statuses) |
| F22 | `pipeline.produce` is one 220-line function holding packaging, footage, judging and rendering, with stage results cached in separate files by different rules. | `pipeline.py` | Verified | Open (see Recommendations) |
| F23 | A brief can be approved with sources that have no URL; they come back later as unverified claims. Video #4's brief has 20 of 23, and its script came back with 62 of 72 claims unverifiable. | `stages/brief.py` | Verified | Fixed (approval needs links or `--accept-unsourced`) |
| F24 | The project is not a git repository: no history and no rollback. | project root | Verified | Fixed |
| F25 | Retries multiply: a judge run is tried up to `judge_retries + 1` times and each try may repeat once for malformed JSON, so one run can cost 4 calls. | `scorer.attempt`, `llm.parse` | Verified in code | Open (documented) |
| F26 | Packaging re-runs `metadata.generate` and hashtag research on every packaging round (up to 3) and again when the virality reviewer asks for a rewrite. | `pipeline.produce.package` | Verified in code | Open |

### P3: low

| # | Finding | Status |
|---|---|---|
| F27 | Google Flow is a manual step (`NEEDED.md`, you make the clips). There are no job ids, timeouts or costs to track; provenance is `ai_clips/prompts.json` and the licence registry. | By design |
| F28 | No pronunciation list for the narrator; Kokoro has no emphasis control. | Open |
| F29 | YouTube quota errors have no backoff; they count as stage failures (now paused after 3, and resumable). | Open |
| F30 | Making a video public outside the pipeline leaves the database saying `SCHEDULED`. | Open |
| F31 | The test suite was one 2,200-line file. New tests are in `tests/test_architecture.py`. | Partly addressed |

### Second pass: the remaining modules

| # | Finding | Where | Evidence | Status |
|---|---|---|---|---|
| F32 | **There is no research stage.** The brief is written from the idea's signals (YouTube video titles and view counts) plus a hand-written dossier when one exists, and is told to use only that. On a topic without a dossier every claim comes from the model's memory with no link, so the fact check can verify almost nothing. Video #4: 62 of 72 claims unverifiable. | `stages/brief.py` `make` | Verified in production | **Open**, the largest remaining gap (see Recommendations) |
| F33 | With no `YOUTUBE_API_KEY` in a live run, idea research silently used three built-in sample videos as its "research signals". | `stages/ideas.py` `find_outliers` | Verified in code | Fixed (stops with the reason) |
| F34 | A channel with a hidden subscriber count was treated as having 1,000, so any of its videos with 10,000 views looked like a 10x outlier. | `stages/ideas.py` `find_outliers` | Verified in code | Fixed (skipped) |
| F35 | Any arXiv link made a source a preprint, even for a paper published at a named venue. This rejected a good rewrite of video #4 (the GPT-3 paper, NeurIPS 2020). | `niche.py` `PREPRINT` | Verified in production | Fixed (`is_preprint` checks for a venue) |
| F36 | A research URL was attached to any claim whose source contained the publication's name as a substring ("AP" inside "Apple"). | `stages/brief.py` `attach_urls` | Verified by test | Fixed |
| F37 | A video made public before its scheduled time took no analytics snapshots until the scheduled time, and they counted from the wrong moment. | `stages/analytics.py` `collect` | Verified: video #3 | Fixed (reads the real publish time from YouTube) |
| F38 | Two copies of the URL/DOI pattern. | `niche.py` | Verified | Fixed |
| F39 | Analytics, title research and pillar balance count a video as published once it is uploaded and scheduled, before it is public. | `niche.distribution`, `analytics` | Verified in code | Open (minor: shifts the pillar mix by one video for about a day) |
| F40 | LLM-written lessons (`docs/LESSONS.md`) go into every brief and script prompt. They are labelled as small samples, but nothing limits how much they steer the writer. | `analytics.lessons_for_writer` | Verified in code | Open (watch it as the log grows) |

Sound on reading: topic scoring keeps research credibility as a hard flag and never mixes in views; title candidates
are rejected in code for being misleading, too long, shouting, dated, off-brand or near-copies of what ranks; the
licence gate fails anything without a record, unknown terms or missing attribution.

### Checked and found sound

- **The publishing gate.** `publishing.decide` is the only rule, the upload calls it itself, an approval is a
  fingerprint of the exact render, captions, title, thumbnail, description and settings, and any change makes it
  stale. A high virality score cannot override a gate. 20 existing tests cover it.
- **Failed evaluations are never scores.** A judge, fact check or audit that errors or answers incompletely is a
  failure that blocks approval (`scorer.attempt`, `virality._attempt`).
- **Topic potential is separate from script quality** and never counted in the script score.
- **Version history.** Every script version is stored; accepted and rejected rewrites are both kept with the reason.
- **Secrets.** Keys come from `.env`; the call log records sizes and timings, never prompts or keys.
- **DRY_RUN** is the default and nothing live runs unless `DRY_RUN=0`.

## Root causes, in one place

| Root cause | Findings it produced |
|---|---|
| Limits counted per run, not per video | F1, F10 |
| "Can still improve" treated as "must be rewritten" | F2, F5 |
| Approval was a total with no floor per criterion | F3, F4 |
| Work recorded only at the end of a multi-step operation | F6, F7 |
| Outputs made after the last check | F8 |
| Artifacts identified by position (line number, file name) instead of by content | F11, F12, F14 |
| Every evaluation re-run from scratch, one call at a time | F15, F16, F26 |
| A noisy measurement compared with a hard threshold | F17 |

## Recommendations still open

0. **A research stage (F32)**, before the brief: one Claude call with web search and fetch enabled that returns
   sources with URLs and the passages that support each claim, saved as the video's dossier. The brief then cites
   real links and the fact check has something to check. This is the most valuable change left.
1. **Stable line ids (F12).** Give every script line a permanent id and key clips, cards and passed footage by it.
   This is the largest remaining risk and it touches `schemas.py`, `assets.py`, `graphics.py`, `review.py`, `render.py`
   and existing media folders. It needs a migration for the videos already on disk, so it was not done in this pass.
3. **A stage record table (F22):** one row per video and stage with input hash, output hash, start, end, retries,
   error and cost. Today the same facts are spread over events, `_review/*.json` and `llm_times.jsonl`.

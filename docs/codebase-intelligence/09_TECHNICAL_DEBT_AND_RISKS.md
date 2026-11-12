# 09. Technical debt and risks

Discovery audit of 2026-11-13. Nothing was changed while auditing. **Confirmed** = shown by reading the code path
end to end, by the live data (read-only), or by a test; **potential** = a plausible failure that was not observed.
Items carried over from [AUDIT_REPORT.md](../../AUDIT_REPORT.md) keep their `F` number.

**Update 2026-11-13 (project audit):** the issues below are now tracked as `AUD-nn` in
[docs/project-audit/ISSUE_TRACKER.md](../project-audit/ISSUE_TRACKER.md), which is the live status. Fixed and verified
that day: P0-1 (template; key rotation is yours), P2-1, P2-2, P2-3 (except the parallax `Popen`, AUD-29), P3-2, P3-4,
P3-6, P3-11, P3-13. P3-7 was wrong: `virality.gate_settings` already fails any non-private upload (now AUD-20, P4).
The audit also found and fixed AUD-04 (failed title/thumbnail plans cached for ever), AUD-05 (`report` crash) and
AUD-06 (Studio CTR not reaching the writer).

Overall: the core safety properties hold. The publishing gate, approval fingerprint, render record, bounded loops,
per-stage failure pause and dry-run default were each traced and behave as documented. The findings below are
mostly about robustness at the edges and maintainability.

## P0: critical

| ID | Finding | Status | Where | Recommendation |
|---|---|---|---|---|
| P0-1 | **A secret is committed.** `.env.example` holds a non-empty `VULTR_API_KEY` value and has been tracked since the first commit (`78d0f12`). No code reads `VULTR_API_KEY`. | Confirmed | `.env.example` | Rotate the key in Vultr now; blank the value; if the repository has ever been pushed anywhere, treat the old value as public. Consider a pre-commit secret scan. |

## P1: high

None found. The previous audit's P0/P1 items (F1-F14) are fixed and their tests pass (262 collected, all passing on
2026-11-12).

## P2: medium

| ID | Finding | Status | Where | Recommendation |
|---|---|---|---|---|
| P2-1 | **Late analytics snapshots are mislabelled.** `collect` stores every due snapshot with `fetch(..., published, now)`, i.e. lifetime-to-*now* data. If `run` doesn't run for a while (PC off), the "6h", "24h" and "48h" rows are all saved together with identical, later data, breaking the "compare videos at the same age" premise used by `report`, `diagnose` and `lessons_for_writer`. Analytics is also day-granular, so 6h/24h are approximate even on time. | Confirmed (code) | `analytics.collect`, `analytics.fetch` | Store `collected_at` vs the snapshot's intended time and skip or flag snapshots collected more than a tolerance late; or record the actual age in the snapshot data and use it in comparisons. |
| P2-2 | **A Telegram failure aborts the whole run.** `approvals.poll(db)` is called at the top of `run_once` outside any try/except; `_telegram` calls `raise_for_status()`. With Telegram configured, an API outage or a revoked token stops every stage of every video on every run until it recovers. The offset is saved only after the loop, so an exception mid-loop also replays updates. Telegram is not configured in the current `.env`. | Potential (only when configured) | `pipeline.run_once`, `approvals.poll`, `approvals.notify` | Wrap `poll` (and `notify` calls) so a messaging failure is logged and the run continues; save the offset per update. |
| P2-3 | **No timeout on ffmpeg/ffprobe.** `media_tools.run`, `evidence._ff`, `qa._audio_seconds`, `assets.is_chroma_key`, `render._parallax_clip` (Popen) have no timeout. A hung ffmpeg (corrupt input, stalled network file) blocks the run forever while it holds `db/run.lock`, so every later scheduled run exits with "another run is working". | Potential | `media_tools.py` and the callers listed | Add generous timeouts (scaled to media length) and surface them as stage errors. |
| P2-4 | **Whole-column JSON read-modify-write without locking.** `metadata` (and `idea`, `script`) are rewritten whole by many paths: produce, `approve`, `publish.record`, `virality <id>`, `studio`, `title`. Only `run` holds a lock; other CLI commands can run during it, and the last writer wins. Upload is protected (the `youtube_id` column is saved too), but keys such as `approval`, `virality` or `studio` can be lost. | Potential | `db.update`, callers | Do not run CLI commands that write a video while `run` works on it, or take `run.lock` (shared/short) in writing commands; or merge keys in SQL (`json_set`). |
| P2-5 (F22) | `pipeline.produce` is a ~250-line function with nested closures sharing mutable state (`meta`, `shots`, `credits`, `background`, `log`), mixing packaging, footage, judging, rendering and Shorts. Hard to test in parts; easy to break by reordering. | Confirmed, open | `pipeline.py` | Split into steps with explicit inputs/outputs; AUDIT recommends a stage-record table (input hash, output hash, retries, cost). |
| P2-6 (F25) | Retries multiply: a judge run is tried `judge_retries + 1` times and each try may repeat once for malformed JSON, plus 15 minutes of network waiting. | Confirmed, open | `scorer.attempt`, `llm.parse` | Count total attempts per evaluation; log it. |
| P2-7 (F26) | Packaging re-runs `metadata.generate` and hashtag research on every packaging round (up to 3) and again when the virality reviewer asks. | Confirmed, open | `pipeline.produce.package` | Cache per (script, feedback). |
| P2-8 (F40) | The tail (2,000 chars) of LLM-written `docs/LESSONS.md` goes into every brief and script prompt with nothing bounding its influence; lessons are written from very small samples. | Confirmed, open | `analytics.lessons_for_writer` | Keep lessons curated by a human, or cap and date-weight them. |
| P2-9 | **Large, multi-purpose modules**: `scorer.py` (1,195 lines), `assets.py` (1,092), `virality.py` (806). Other modules use private helpers across boundaries (`virality` → `scorer._numbered`). | Confirmed | stages | Split by responsibility when next touched (e.g. scorer: judges / facts / rules / loop / report). |
| P2-10 | **Thin tests in some areas**: no test for `llm._parse_cli` / `_parse_api` response handling, `youtube_auth`, the ffmpeg failure path in `render`, narration failure, a research-call failure through the brief, a kill during footage selection (TEST_REPORT "not tested"), `approvals.poll` error paths, or P2-1. | Confirmed | `tests/` | Add focused tests when touching these modules. |

## P3: low

| ID | Finding | Status | Where |
|---|---|---|---|
| P3-1 | `db.Status.RENDERED` is defined and never set (dead). `NEEDS_HUMAN` remains only for legacy rows. | Confirmed | `db.py` |
| P3-2 | `metrics.snapshot` column comment says `24h | 72h | 7d | 28d`; real names are `6h, 24h, 48h, 7d, 28d`. | Confirmed | `db.SCHEMA` |
| P3-3 | Foreign keys are declared but not enforced (`PRAGMA foreign_keys` is 0); `events.video_id` has no FK. No delete path exists, so no orphans today. | Confirmed (live DB) | `db.py` |
| P3-4 | `create_video` commits the insert and the "created" event separately (not one transaction, unlike `set_status`). | Confirmed | `db.create_video` |
| P3-5 | `add_script_version` numbers by `COUNT(*)+1` with no unique `(video_id, version)`. Safe under the run lock; concurrent `improve` + `run` could duplicate a number. | Potential | `db.add_script_version` |
| P3-6 | `retry <id>` with an unknown id crashes with `TypeError` (`db.get` returns None). `show <id>` likewise. | Confirmed | `__main__.py` |
| P3-7 | ~~`upload.privacy` validation accepts `unlisted`/`public`, but every upload also sends `publishAt`.~~ Corrected 2026-11-13: `virality.gate_settings` fails any non-private setting, so such a config never uploads (AUD-20, informational). | Not a defect | `config.settings_problems`, `virality.gate_settings` |
| P3-8 | A failed Short upload is only noted; nothing retries it later (the video is already `SCHEDULED`). | Confirmed | `pipeline.publish` |
| P3-9 | `research.page_text` fetches any URL the model returns (redirects followed) with no scheme/host filter: a local-network address would be requested. Low impact on a single-user PC. | Potential | `research.page_text` |
| P3-10 | The Claude CLI gets the system prompt and JSON schema as command-line arguments. Windows limits a command line to 32,767 characters; measured: writer system prompt 15.1k chars, largest schema (`Brief`) 3.5k. Growth of `style_guide.md` or `niche.yaml` text could hit the limit. | Potential | `llm._parse_cli` |
| P3-11 | `numpy` and `onnxruntime` are imported directly but only installed transitively; all requirements are `>=` with no lock file. | Confirmed | `requirements.txt` |
| P3-12 | Some thresholds are constants in code rather than settings: QUALITY_CHECKLIST P3 5% and P8 2% shares, N2/N3 pace and pause rules, analytics `MIN_VIEWS`/`MIN_IMPRESSIONS`/`CTR_FLOOR`/`MIN_HOURS`, `render.MAX_SHOT_SECONDS`, `llm.CLI_TIMEOUT_S`, Flow `BUDGET = 800` (uncommitted). | Confirmed | review, analytics, render, llm, flow_credits |
| P3-13 | `visual_plan.frames` calls ffmpeg in a loop outside its try block; a `TimeoutExpired` there becomes a stage error, and a frame file left by an earlier check with the same name could be reused if ffmpeg fails. | Potential | `visual_plan.frames` |
| P3-14 | A preview image that fails to load is skipped by vision vetting, so that stock result is judged on tags alone (the later footage review still sees it). | Confirmed (by design) | `assets.vet_candidates` |
| P3-15 | Any edit to `docs/VIRALITY_CHECKLIST.md`, even whitespace, changes its version hash and invalidates every stored evaluation and approval. | Confirmed (by design) | `virality.parse_checklist` |
| P3-16 (F29) | YouTube quota errors have no backoff; they count as stage failures. | Open | ideas, title_plan, upload |
| P3-17 (F30, F39) | No status after `SCHEDULED`: a video stays `SCHEDULED` after going public; pillar mix and analytics count scheduled-but-private videos as published. | Open | db, niche.distribution |
| P3-18 (F28) | Pronunciation respellings now exist (writing upgrade); Kokoro still has no emphasis control. | Partly fixed | voice |
| P3-19 | Telegram offset file lives at `ROOT/db/telegram_offset.txt` regardless of `YTAUTO_DB`. | Confirmed | `approvals.OFFSET_FILE` |
| P3-20 | Tooling: `.claude/settings.json` runs `graphify hook-guard` on every Bash/Grep/Read/Glob, but `graphify` is not installed and `graphify-out/` does not exist. | Confirmed | `.claude/settings.json` |

## Not problems (checked)

- No SQL injection surface: all values are bound parameters; column names in `update` come from internal kwargs.
- No `shell=True`; subprocess arguments are lists.
- No secrets are logged: `llm_times.jsonl` holds sizes, timings, tokens, cost and error text only.
- Circular imports all resolve (lazy imports), see [07](07_DEPENDENCY_MAP.md#circular-dependencies).
- `ElevenLabs` and research requests have timeouts; YouTube uploads are resumable.

## Suggested order

1. P0-1 (rotate the key).
2. P2-2 and P2-3 (one bad dependency must not stall every run).
3. P2-1 (measurement correctness feeds the writer).
4. P2-4 (document "don't write while `run` works", or lock).
5. P2-5 / P2-9 refactors only alongside feature work, with tests first (P2-10).

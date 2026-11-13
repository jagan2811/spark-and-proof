# Fix action plan

For the 20 issues left open or accepted after the 2026-11-13 audit. Status lives in [ISSUE_TRACKER.md](ISSUE_TRACKER.md);
evidence and root causes in [PROJECT_AUDIT_REPORT.md](PROJECT_AUDIT_REPORT.md). Update the tracker row as each item
moves (Open → In Progress → Fixed → Verified).

**Sizes** are rough: **S** about an hour, **M** about half a day, **L** a day or more, each including its tests.
**Decision** marks where your choice comes first.

## Order at a glance

| Phase | Goal | Items | Size |
|---|---|---|---|
| 0. Now (you) | Close the security hole; land what's already fixed | AUD-01 rotation, commit the audit fixes | S |
| 1. Quick safety fixes | No lost data, no silent hang | AUD-13, AUD-29, AUD-24, AUD-31, AUD-30 | M |
| 2. Tests first | Safety net before any refactor | AUD-27 | M |
| 3. External limits | Survive quota, length and untrusted URLs | AUD-25, AUD-22, AUD-21 | M |
| 4. Status model | Know when a video is really public | AUD-26 | M |
| 5. Cost and speed | Fewer repeated Claude calls, measured | AUD-15 | M |
| 6. Structure | Smaller, testable units | AUD-14, AUD-17, AUD-18, AUD-23 | L |
| 7. Decisions | Policy, not code | AUD-16, AUD-28 | S |
| Kept as accepted | Re-check only if conditions change | AUD-19, AUD-20, AUD-32 | — |

Phases 1-3 are independent of each other once phase 0 is done. Phase 6 depends on phase 2.

---

## Phase 0: now (you)

1. **Rotate the Vultr key (AUD-01).** Create a new key in the Vultr console, put it in `.env`, revoke the old one.
   The old value stays in git history (`78d0f12`); the repository has no remote, so it hasn't left this PC through git.
2. **Commit the audit fixes** separately from your Flow-credits work (`flow_credits.py`, the `credits` command, the
   `visual_plan` hook and its test). The two are interleaved in `ytauto/__main__.py` and `stages/visual_plan.py`, so
   only the audit hunks get staged.
3. ~~Until AUD-13 lands, don't run writing commands during a run.~~ Landed: they now refuse while a run works.

Done when: the old key is revoked; `git log` shows the audit commit; `git status` still shows your Flow-credits work.

## Phase 1: quick safety fixes

**Done 2026-11-13** (AUD-13 with option (a)): all five verified, 7 new tests, full suite 288 passed. Details in the
tracker. The steps below are kept as the record of what was planned.

### AUD-13 · Stop lost updates to `metadata` (P2) · M · **Decision**
- **Options:** (a) writing commands take `db/run.lock` without blocking and refuse with "a run is working, try again
  in a few minutes" (simple, matches today's model); (b) merge keys in SQL with `json_set` (SQLite 3.50.4 here
  supports it) so concurrent writers never overwrite each other's keys. **Recommended: (a) now**, (b) only if you
  often need commands during a run.
- **Steps (a):** a small helper around `pipeline.single_run` used by `approve`, `reject`, `improve`, `rebrief`,
  `research`, `title`, `retry`, `virality`, `studio`, `credits`; read-only commands (`status`, `show`, `diagnose`,
  `report`) stay free.
- **Files:** `ytauto/__main__.py`, `ytauto/pipeline.py`.
- **Tests:** with the lock held, each writing command exits with the message and changes nothing; read-only ones work.
- **Done when:** tests pass; WORKFLOW.md says which commands wait for a run.

### AUD-29 · Time limit on the parallax render (P3) · S
- **Steps:** write frames with a deadline (`media_tools.TIMEOUT_S`); read ffmpeg's stderr on a thread so a full pipe
  can't block; kill and raise on timeout.
- **Files:** `ytauto/stages/render.py`.
- **Tests:** a fake `Popen` that never exits → `RuntimeError` naming the clip; a normal run is unchanged.

### AUD-24 · Retry a failed Short upload (P3) · S
- **Steps:** in `run_once`, for `SCHEDULED` videos whose `metadata.short` exists without `youtube_id`, call
  `upload.upload_short` again (it re-checks the publishing decision itself), at most `pipeline.max_stage_failures`
  times, with the stage label `short`.
- **Files:** `ytauto/pipeline.py`.
- **Tests:** first upload of the Short fails → the next run uploads it once; a success is never repeated; three
  failures pause it.
- **Watch:** only before the video's `publish_at`; a Short uploaded after the long video is public is still fine,
  but say so in the note.

### AUD-31 · Telegram offset next to the database (P3) · S
- **Steps:** derive the offset path from `cfg.db_path.parent` (pass `cfg` to `poll`); move an existing
  `db/telegram_offset.txt` is unnecessary (same folder in production).
- **Files:** `ytauto/approvals.py`, `ytauto/pipeline.py`. **Tests:** with `YTAUTO_DB` in a temp dir, the offset lands there.

### AUD-30 · Keep tests away from the real lessons log (P4) · S
- **Steps:** make the lessons path follow an env override (`YTAUTO_LESSONS`, default `docs/LESSONS.md`) and set it in
  the test fixture.
- **Files:** `ytauto/stages/analytics.py`, `tests/test_pipeline.py` (`env` fixture).
- **Tests:** a test that runs `analytics.review` with a stub LLM writes only to the temp file.

## Phase 2: tests first (AUD-27) · M

**Done 2026-11-13:** all rows below are covered by `tests/test_coverage_2026_11_13.py` (20 tests, all passing on the
existing code, so no bug was found; the malformed-answer and outage rules were mutation-checked). Not covered:
a kill in the middle of footage selection.

Write these before phases 5-6 touch the code they cover:

| Area | Test |
|---|---|
| `llm._parse_cli` | stubbed `subprocess.run`: valid `structured_output`; older text-JSON answer; `is_error` with "login" / "limit"; non-JSON stdout; schema mismatch; timeout |
| `llm._parse_api` | stubbed client: refusal, `max_tokens`, missing `parsed_output`, rate limit |
| `llm.parse` | malformed answer retried once; network error waited out then raised after the deadline (fake clock) |
| `youtube_auth.credentials` | expired token refreshes; revoked token → interactive login only when asked |
| Produce failures | ffmpeg failure inside `render.render` → stage error, render record stays "rendering", old `final.mp4` not approvable |
| Narration failure | Kokoro raises → stage error, no `timings` saved |
| Research failure | research call fails → brief still written, problems name the failure |

Done when all pass offline and the full suite stays green.

## Phase 3: external limits

**Done 2026-11-13:** AUD-21 with the strict default (public addresses only), AUD-22 via `--system-prompt-file`
(confirmed with one live call: the model followed an instruction found only in the file), AUD-25 with a new `ytauto/quota.py`. 15 tests, full
suite 323 passed.

### AUD-25 · YouTube quota backoff (P3) · M
- **Steps:** recognise `quotaExceeded`/`dailyLimitExceeded` from `googleapiclient.errors.HttpError` and from the
  research `_get`; record "quota exhausted until midnight Pacific" and skip YouTube calls until then, instead of
  failing the stage (which counts towards the pause).
- **Files:** `stages/ideas.py`, `stages/title_plan.py`, `stages/shorts.py`, `stages/upload.py`, `pipeline.py`.
- **Tests:** a quota error doesn't count as a stage failure and the call isn't repeated in the same run.

### AUD-22 · Don't pass the system prompt on the command line (P3) · S
- **Steps:** use the CLI's file option for the system prompt if the installed `claude` supports one (check
  `claude --help` first), otherwise prepend it to stdin with a clear separator. Keep the JSON schema argument only if
  it stays small, or pass it the same way.
- **Files:** `ytauto/llm.py`. **Tests:** a 40,000-character system prompt never reaches `argv`.
- **Watch:** this changes every Claude call; run one dry run and one small live call (your go-ahead) before relying on it.

### AUD-21 · Research fetches only public web pages (P3) · S · **Decision** (how strict)
- **Steps:** before `requests.get`, resolve the host and refuse loopback, private, link-local and reserved addresses;
  allow only `http`/`https`; re-check after redirects (`allow_redirects=False` and follow manually, max 5).
- **Files:** `stages/research.py`. **Tests:** `http://127.0.0.1`, `http://10.0.0.5`, a redirect to localhost → "not
  checkable"; a public URL still fetched.

## Phase 4: status model (AUD-26) · M · **Decision**

**Done 2026-11-13.** One change from the proposal below: the pillar mix still counts every uploaded video, as
`niche.yaml` defines it (`basis: published_videos`, "only videos uploaded to YouTube count"), so no business rule
changed. Also new: a video still private after its time isn't measured (its snapshots could never be retaken).
- **Proposal:** add `PUBLISHED` after `SCHEDULED`, set by `analytics.actual_publish` when YouTube reports the video
  public (and checked once at the scheduled time).
- **Every reader of `SCHEDULED` changes** (found by grep): `niche.distribution`, `analytics.collect`,
  `analytics.performance_patterns`, `analytics.report`, `__main__` `diagnose`. Each must read both statuses; pillar
  mix and lessons should count only `PUBLISHED`.
- **Also:** `db.Status`, `db.WAITING`, README/WORKFLOW status lists, `04_EXECUTION_FLOWS.md` diagram.
- **Migration:** none needed: existing rows move on the next run when YouTube reports them public.
- **Tests:** a private scheduled video doesn't count in the pillar mix; it becomes `PUBLISHED` once public; analytics
  keep collecting for both.

## Phase 5: cost and speed (AUD-15) · M

**Done 2026-11-13: measured, re-scoped.** The 232 logged calls (11-12 Nov) by schema, most expensive first:

| Call | Calls | Minutes | Cost $ |
|---|---|---|---|
| ClipReviews (footage review) | 33 | 13.0 | 6.55 |
| ClaimVerification (fact check) | 8 | 28.4 | 5.67 |
| Script (writer) | 6 | 26.1 | 4.64 |
| SceneCards | 9 | 17.7 | 2.93 |
| FrameReview | 19 | 9.7 | 2.78 |
| RetentionAudit | 8 | 15.4 | 2.69 |
| ClipCheck (Gate 2) | 57 | 12.4 | 2.34 |
| ScoreCard (judges) | 16 | 10.9 | 1.93 |

No packaging call (metadata, hashtags, title/thumbnail plans, virality judges) was logged in that window, and lines
carried no video id, so steps 2-3 below had nothing to measure against. Hashtags are already cached per video, and
only 1 of 232 calls was a malformed answer. Instead, every call is now labelled with its video and stage, and
`python -m ytauto calls [--video N]` sums the log. Next: run it after the next live produce and decide cuts from that.
1. **Measure first.** From `llm_times.jsonl`, count calls and time per stage (`call` = schema name) for the last
   produced video. Record the numbers in this file.
2. **F26:** cache `metadata.generate` and `shorts.hashtags` per (script hash, feedback) inside one `produce`; a
   packaging round with no new feedback reuses them.
3. **F25:** count total attempts per evaluation (judge retries × malformed retries) and log it; cap at one
   malformed-JSON retry per evaluation, not per try.
- **Done when:** the same video needs measurably fewer calls (target: packaging calls per produce at most halved),
  with identical decisions in the dry-run suite.

## Phase 6: structure (after phase 2)

**Done 2026-11-13.** `produce` split into steps sharing a `_Production` (99 lines left, the footage rounds); one
retry policy; dead code removed; thresholds in `settings.yaml` with today's values. Splitting `scorer.py`, `assets.py`
and `virality.py` further is left for when each is next edited. The split surfaced AUD-33 (title strategies recorded
only for locked titles), fixed. Not done as separate commits per item: they are one uncommitted change for you to review.

| Item | Steps | Size |
|---|---|---|
| AUD-14 `produce` | Extract `package`, `judge`, `revise_or_fail`, the footage loop into module functions taking a small `ProduceState` dataclass; no behaviour change; diff-test with the dry run end to end | L |
| AUD-17 modules | One retry helper (`scorer.attempt` with the settings section as a parameter) used by virality; make `scorer._numbered` public; split `scorer.py` into judges / facts / rules / loop only when next edited | M |
| AUD-18 dead code | Remove `Status.RENDERED` (check the live DB has no such rows first), `require_ffmpeg` (or call it from `run`), `script._target_words`, `script.flow_requests`, `virality.AFTER_RENDER_GATES`, `evidence.WORD`, `parallax.DEPTH_URL`, unused imports `StockRescue`, `difflib`, local `n` in `graphics.thumbnail_bg` | S |
| AUD-23 thresholds | Move checklist P3/P8 shares, N2/N3 rules, analytics floors, `MAX_SHOT_SECONDS`, `CLI_TIMEOUT_S`, Flow `BUDGET` into `settings.yaml` with `SETTING_LIMITS` ranges and the current values as defaults | M |

Rule for this phase: one item per commit, full suite after each, `docs/codebase-intelligence/07` and `09` updated.

## Phase 7: decisions

**Done 2026-11-13.** You chose "whole recent entries" for AUD-16 and "remove the hooks" for AUD-28. One
adjustment: each real entry is about 2,400 characters, past the 2,000 budget, so the newest qualifying entry always goes in
whole and older ones only while they fit; the 100-view floor applies when reading as well as writing. The whole plan
is now done; only the three accepted items below remain.

- **AUD-16 lessons steering the writer.** Options: keep as is; cap to the last N lessons with dates; or require a
  human "keep" mark before a lesson reaches prompts. Recommended: dated entries, last 10, and only from videos with
  at least 100 views.
- **AUD-28 graphify.** Either install graphify and build the graph (then CLAUDE.md's rules apply), or remove its hooks
  from `.claude/settings.json`. Today the hooks call a missing tool on every search and read.

## Accepted (no work planned)

| ID | Why accepted | Revisit when |
|---|---|---|
| AUD-19 | FKs unenforced, version = COUNT+1: one writer under the run lock, no delete path | anything starts deleting rows or writing concurrently |
| AUD-20 | Non-private `upload.privacy` can't publish (gate blocks it) | you want unlisted uploads |
| AUD-32 | Checklist edits invalidate evaluations; preview-less stock skips visual vetting | by design |

## How each fix is done

1. Read the issue's evidence; grep every caller of what changes (07_DEPENDENCY_MAP).
2. Write the failing test first; see it fail.
3. Fix; run the issue's tests, then `.venv\Scripts\python -m pytest tests -q`.
4. Update the tracker row, CHANGELOG, and the owning doc.
5. Commit one issue per commit. No live command without your say-so.

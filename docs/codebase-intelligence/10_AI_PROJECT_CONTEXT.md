# 10. AI project context: decisions, business rules, pitfalls

For AI coding sessions. Read [AI_CONTEXT.md](../../AI_CONTEXT.md) first (the map); this page is the "why" and the
"watch out". It does not repeat the flows (04) or the risk list (09).

## Critical architectural decisions (keep them)

| Decision | Why it exists | Evidence |
|---|---|---|
| One process, one SQLite file, status-driven `run` on a schedule | A single creator's PC; crash-safe by design; no infrastructure | `pipeline.run_once` |
| `run` is exclusive (`db/run.lock`) | Two runs double-rendered and could double-upload | AUDIT F9 |
| Every Claude call through `LLM.parse` with a schema and a `fake` | Structured answers only; full dry run; one log | `llm.py` |
| Only research gets web tools; image reads get `Read` only | Prompt-injection surface kept to one, schema-bound call | TEST `test_web_tools_are_given_only_to_the_research_call` |
| Claude Code CLI provider by default, API key stripped | Pro subscription instead of API billing | README, `llm._parse_cli` |
| LLMs judge, code decides | Judges are noisy (±5 points measured); thresholds must be deterministic | AUDIT F17, `virality.consensus`, `visual_plan.decide` |
| A failed evaluation is never a score | Errors used to look like passes | `scorer.attempt`, `EVALUATION_FAILED` |
| Rewrite limits per run **and** per video; only criteria under 7 get fixes; rewrites kept only if `compare` accepts | 20 versions of one script and wandering scores | AUDIT F1-F4 |
| An approved script is never rewritten automatically (`auto_revise_rounds: 0`) | Approval must mean something | AUDIT F5 |
| `publishing.decide` is the only publishing rule and the upload calls it itself; approval is a content fingerprint | Nothing can upload around a gate or after a change | `publishing.py` |
| Render record `rendering`/`done` + script hash | A stale `final.mp4` was once approvable | AUDIT F11 |
| Upload steps recorded one by one | A failed thumbnail caused a full re-upload | AUDIT F7 |
| Short checked before upload, failure never blocks the video | A 9-minute "Short" was scheduled | AUDIT F8 |
| Stable line ids, renumbering in `realign.run` | 15 cards played under the wrong lines | AUDIT F12 |
| Research quotes verified against the page | 62 of 72 claims were unverifiable from memory | AUDIT F32 |
| Shorts ignored as topic demand; ≥ 2 channels to recommend | Topics picked from Shorts underperformed | GROWTH_AUDIT |
| Missing analytics stored as unknown, never 0 | Zeros were read as performance | GROWTH_AUDIT |
| No roadmap lines ("by the end you'll know") | Both published examples sit in measured retention drops | GROWTH_AUDIT, style guide |
| Thumbnails not dimmed | 2.6-2.7% CTR on dark thumbnails | CHANGELOG 2026-11-11 |
| Google Flow is manual (`CLIPS_NEEDED`) | No API; prompts are gated (Gate 1), clips checked (Gate 2) | VISUALS.md |
| Nothing is deleted | Recoverability; audit trail | realign, rebrief, versions |

## Business rules (enforced in code)

- **Brand**: always "Spark and Proof" (never "&"); first section "The Spark", last "The Proof"; outro line appended
  by code (`script._with_outro`); `niche.brand_problems` rejects wrong names.
- **Format**: target 14 min, allowed 10-18 (QA adds -15 s/+30 s for intro/outro); Spark ≤ 40 words and must ask a
  question; ≥ 3 sources; ≥ 4 sections; label ≤ 6 words; title ≤ 60 chars; thumbnail text ≤ 4-5 words.
- **Script approval** (`scorer.approval`): no failed evaluation; no blocking issue (mandatory structure, critical
  facts, uncertainty wording, unpaid curiosity loops, weak opening, misleading packaging, `blocking_rules` length and
  banned phrases); quality ≥ 70; hook, storytelling, curiosity_retention, payoff_ending each ≥ 7.
- **Facts**: CONTRADICTED blocks; critical UNSUPPORTED/NEEDS_HUMAN_REVIEW needs a human; preprints must be said to
  be not peer-reviewed; sensitive topics (health etc.) need human review when critical; numbers exactly as sourced.
- **Brief approval** needs a URL or DOI per claim, or `--accept-unsourced` (recorded).
- **Video readiness**: QA passes, all 24 quality items pass, virality ≥ 80 on the finished file (estimate may be 5
  under before rendering), every gate PASS except the human gate.
- **Upload**: private + scheduled `publishAt`; `containsSyntheticMedia` true while realistic AI visuals are used;
  category 27 (Education); not made for kids.
- **Ideas**: one primary pillar by tie-break rules; red lines (medical/investment advice, election predictions...)
  and duplicates dropped; pillar balance bonus is capped and never rescues weak evidence.
- **Pre-publish scores are never changed by results**; analytics only informs future videos.

## Development conventions

- Python 3.13, `from __future__ import annotations`, type hints, plain-English docstrings that say *why*.
- Stages are modules of functions (few classes): `make`/`plan`/`ensure`/`check`/`write_report` naming, cached
  results in `media/<id>/` keyed by input hashes, `_fake*` helpers at the bottom for dry runs.
- New Claude call: add a pydantic model in `schemas.py`, call `llm.parse(..., fake=...)`, validate the answer with a
  `problems()` function and wrap it in `scorer.attempt` when it is an evaluation.
- New tunable: YAML + `config.SETTING_LIMITS` range + default in code (`scorer.SCORING_DEFAULTS`,
  `visual_plan.DEFAULTS`, ...).
- New status: add to `db.Status`, `Status.APPROVALS` if a human passes it, `db.WAITING`, the `run_once` dispatch,
  WORKFLOW.md and README.
- Writes: `db.set_status` for transitions with a human-readable note; `db.note` for everything else.
- Tests: offline only (`StubLLM`, `FakeYouTube`, temp DB/media via `YTAUTO_DB`/`YTAUTO_MEDIA`), new ones in
  `tests/test_architecture.py`, names that read as sentences (`test_a_failed_judge_is_never_a_score...`).
- Commits end with the co-author line from the session's system reminder; CHANGELOG gets a dated entry.

## Common pitfalls

1. **Editing a parsed doc casually.** `docs/VIRALITY_CHECKLIST.md` (format + version hash), `docs/QUALITY_CHECKLIST.md`
   (table shape), `config/style_guide.md` (changes all writing and judging), `docs/LESSONS.md` (steers the writer).
2. **Running live by accident.** `.env` currently has `DRY_RUN=0`. Any `run`, `ideas`, `research`, `improve`,
   `virality`, `performance` from the repo root spends Claude usage and YouTube quota and touches the real channel.
   For experiments set `DRY_RUN=1` in the command's environment and point `YTAUTO_DB`/`YTAUTO_MEDIA` at a temp dir.
3. **Breaking a cache key.** Changing what goes into `script.voice_hash` re-records every narration; changing the
   `fingerprint` inputs voids every approval; changing claims-cache inputs reruns the biggest call.
4. **Moving a lazy import to module level** creates an import cycle (see 07).
5. **Keying per-line data by line number.** Use line ids and let `realign.run` renumber.
6. **Treating an LLM error as a pass**, or defaulting a missing measurement to 0 / "ok".
7. **Adding a second approval or upload path.** Route through `approvals.approve` and `publishing.require_publishable`.
8. **Assuming docs are current.** Dated reports (AUDIT, TEST, GROWTH, VISUALS, WRITING_UPGRADE) are snapshots;
   verify against code. Older docs use `D:\Youtube` paths; this checkout is `D:\Youtube_v2` (another checkout
   exists at `D:\Youtube`, same commit as of 2026-11-12).
9. **Overwriting `metadata` with a stale copy** (whole-column JSON). A new CLI command that writes must be added to
   `__main__.WRITES` so it waits for a running `run` (AUD-13). Within a run, re-read with `db.get` just before updating, as
   `pipeline.publish.record` does.
10. **New per-line data that realign doesn't know about.** Anything stored per script line must be renumbered in
    `realign.run` when lines are cut or moved (see `flow_credits.renumber`, the latest one added), or it points at the
    wrong line after the next edit. And check `git status` before committing: don't commit others' work-in-progress.

## Rules for future work in this project

1. Understand a file's role and its callers (07, grep) before modifying it.
2. Before changing a function, inspect its callers and related implementations; before changing a stage's output,
   find every reader of the file or JSON key it writes.
3. Before a schema change, inspect every query and JSON consumer; changes are additive (05).
4. Before changing a CLI command or a stage contract (06), inspect every caller, test and doc that uses it.
5. Preserve business logic unless the user asks to change it.
6. Reuse existing utilities (07 "Shared utilities"); don't add a second implementation.
7. Keep backward compatibility with existing DB rows and media folders (older videos have `NEEDS_HUMAN`, no line
   ids, no render record; the code accepts each).
8. Add or update tests for every meaningful change; run the full suite.
9. Check the change against the other workflows (04), especially dry run.
10. Update docs when behaviour changes (CLAUDE.md "Keeping docs current"), including this folder.
11. Never claim something works without running it; say what was not verified.

## Known unknowns

- Live behaviour of Gate 2 on a real Flow clip, the upload-resume path against real YouTube, and behaviour at Claude
  Pro usage limits are tested with stubs only (TEST_REPORT, VISUALS).
- The research stage has since run live (`media/00010/research.md` exists), unlike TEST_REPORT's note; its quality
  and cost have not been reviewed here.
- Rubric and topic-score weights are uncalibrated (needs ~10+ videos with data).
- Whether `--system-prompt` length will hit the Windows limit as config text grows (09 P3-10).
- Internal behaviour of `assets.make_shots`, `render.render` and `evidence.collect` was traced at the level of
  inputs, outputs and decisions, not line by line.

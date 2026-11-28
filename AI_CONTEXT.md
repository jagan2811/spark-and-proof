# AI context: Spark and Proof (`ytauto`)

The entry point for AI coding agents. Short on purpose: each section links to the document that owns the detail.
Written 2026-11-13 from the code; when this file and the code disagree, the code wins (and this file needs fixing).

## What it does

A Python 3.13 command-line pipeline that produces a faceless science YouTube channel: finds topics, researches them
on the web, writes and scores scripts, narrates, assembles footage, renders, checks quality and honesty, uploads
privately on a schedule, then measures results. Three human checkpoints (idea/brief, script, final video).
→ [01 overview](docs/codebase-intelligence/01_PROJECT_OVERVIEW.md)

## How it works (one paragraph)

Each video is a row in `db/videos.sqlite` with a `status`. `python -m ytauto run` (every 30 min) takes each row one
stage forward according to its status: research + brief → script loop → produce (voice, footage, checks, render) →
upload; then collects analytics. Humans run `approve <id>` to pass checkpoints. All Claude calls go through
`llm.LLM.parse` with a pydantic schema; LLMs judge, code decides. Large artefacts live in `media/<id:05d>/`.
→ [03 architecture](docs/codebase-intelligence/03_SYSTEM_ARCHITECTURE.md), [04 flows](docs/codebase-intelligence/04_EXECUTION_FLOWS.md)

## Where things live

| Feature | Files |
|---|---|
| CLI commands | `ytauto/__main__.py` |
| Stage dispatch, produce, publish, run lock | `ytauto/pipeline.py` |
| Statuses, schema, DB access | `ytauto/db.py` |
| Config loading and validation | `ytauto/config.py`, `ytauto/niche.py`, `config/*.yaml` |
| Claude gateway | `ytauto/llm.py`, models in `ytauto/schemas.py` |
| Approvals (CLI, Telegram) | `ytauto/approvals.py` |
| Publishing rule, approval fingerprint, render record | `ytauto/publishing.py` |
| Ideas and topic score | `stages/ideas.py`, `stages/topics.py` |
| Web research | `stages/research.py` |
| Brief | `stages/brief.py` |
| Script writing / scoring / rewrite loop | `stages/script.py`, `stages/scorer.py`, `config/style_guide.md`, `config/scoring_rubric.yaml` |
| Narration, captions | `stages/voice.py`, `stages/captions.py` |
| Footage (stock, graphics, AI clips) | `stages/assets.py`, `stages/graphics.py`, `stages/visual_plan.py`, `stages/realign.py` |
| Render, QA | `stages/render.py`, `stages/parallax.py`, `stages/intro.py`, `stages/cta.py`, `stages/qa.py`, `ytauto/media_tools.py` |
| Quality checklist, virality score, gates | `stages/review.py`, `stages/virality.py`, `stages/evidence.py`, `stages/licensing.py`, `docs/*_CHECKLIST.md` |
| Titles, thumbnails, description, Short | `stages/title_plan.py`, `stages/thumbnail_plan.py`, `stages/metadata.py`, `stages/shorts.py` |
| Upload | `stages/upload.py`, `ytauto/youtube_auth.py`, `ytauto/quota.py` (YouTube quota waits) |
| Google Flow credit ledger | `stages/flow_credits.py` (`credits` command; renumbered by `realign`) |
| Checking hand-written Flow prompts | `stages/visual_plan.py` (`read_prompt_file`, `check_prompts`; `prompts` command) |
| Analytics, lessons | `stages/analytics.py`, `docs/LESSONS.md` |

→ [02 structure](docs/codebase-intelligence/02_PROJECT_STRUCTURE.md)

## How modules communicate

Function calls inside one process; no queues. The DB carries decision state (status, script, scores, metadata JSON);
files in `media/<id>/` carry artefacts and caches, tied to the DB by hashes (`timings.script_sha`, render id,
checklist version, approval fingerprint). Several import cycles are broken by imports inside functions: keep them there.
→ [07 dependency map](docs/codebase-intelligence/07_DEPENDENCY_MAP.md)

## Database essentials

`videos` (one row per video, JSON columns `idea, script, score_card, timings, metadata, qa`) ← `script_versions`
(every evaluated script), `metrics` (one per analytics snapshot), `events` (every status change and note). Change
status only with `db.set_status`; append-only history; additive schema changes only.
→ [05 database](docs/codebase-intelligence/05_DATABASE_ARCHITECTURE.md)

## Running things

```bash
.venv\Scripts\python -m pytest tests -q
```

```bash
.venv\Scripts\python -m ytauto status
```

- `.env` in this checkout sets `DRY_RUN=0` (live). Anything beyond `status`/`show`/tests from the repo root acts on the
  real channel and spends Claude usage and quota. To experiment, run with `DRY_RUN=1` and point `YTAUTO_DB` and
  `YTAUTO_MEDIA` at a temporary folder.
- Workflows and commands: [WORKFLOW.md](WORKFLOW.md); setup: [README.md](README.md);
  integrations and CLI table: [06](docs/codebase-intelligence/06_API_AND_INTEGRATIONS.md);
  config and env vars: [08](docs/codebase-intelligence/08_CONFIGURATION_GUIDE.md).

## Do not modify casually

| File | Why |
|---|---|
| `docs/VIRALITY_CHECKLIST.md` | Parsed with a strict format; its text hash versions every evaluation and approval |
| `docs/QUALITY_CHECKLIST.md` | Table rows read by code |
| `config/style_guide.md` | Injected into every writer and judge prompt |
| `docs/LESSONS.md` | Appended by code; fed to the writer |
| `config/*.yaml` | Validated at start-up; values change behaviour everywhere |
| `ytauto/publishing.py`, `stages/upload.py`, `approvals.py` | The safety gate for publishing |
| `scorer.approval`, `scorer.compare`, `write_and_improve` limits | The bounded loop that once ran away |
| `db.SCHEMA`, `db/videos.sqlite` | Live channel state; never edit or reset |
| `.env`, `config/client_secret.json`, `config/token.json` | Secrets |

## Limitations and technical debt (top items)

Live status: [docs/project-audit/ISSUE_TRACKER.md](docs/project-audit/ISSUE_TRACKER.md) (33 issues, 30 fixed on
2026-11-13; the rest accepted); order of the rest: [ACTION_PLAN.md](docs/project-audit/ACTION_PLAN.md).

- A Vultr key was committed in `.env.example` (value now blanked; the key itself still needs rotating). AUD-01
- Commands that change a video refuse while `run` holds `db/run.lock` (`__main__.WRITES`); add any new writing
  command to that set.
- `scorer.py`, `assets.py`, `virality.py` are still large (split them when next edited). AUD-17
- Google Flow clips are made by hand; the YouTube API project is unaudited (uploads stay private).

## Conventions and rules

Decisions, business rules, conventions, pitfalls and the rules for future changes:
→ [10 AI project context](docs/codebase-intelligence/10_AI_PROJECT_CONTEXT.md). Project instructions: [CLAUDE.md](CLAUDE.md).

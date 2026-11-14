# 01. Project overview

Generated 2026-11-13 from the code at commit `d218f9f` plus the Flow-credits work then in the tree (committed 2026-11-14 as `9765d89`). Where this
set and the code disagree, the code wins. Index: [README of this folder](#documents-in-this-folder).

## Purpose

`ytauto` runs the faceless YouTube channel **Spark and Proof** (@SparkAndProof, "Science, explained with evidence").
It takes a video from idea to a private, scheduled YouTube upload and then measures it, with three human checkpoints
that cannot be skipped. Every video opens with "The Spark" (a surprising question) and closes with "The Proof" (what
the evidence shows) and a fixed outro line.

Business objectives, as the code enforces them:

1. **Accuracy first.** Every claim is traced to web research whose quotes are checked against the real page; a
   contradicted claim blocks publishing; uncertainty must be said aloud (`niche.yaml` `research`, `evidence_levels`).
2. **Retention-driven storytelling.** Scripts are judged on an 8-criterion rubric and rewritten in a bounded loop;
   openings, curiosity loops and payoffs have their own hard minimums.
3. **Honest packaging.** Titles and thumbnails are generated, scored and checked for being misleading; a misleading
   pairing blocks upload.
4. **Nothing publishes without a human.** Upload requires a recorded human approval that fingerprints the exact render
   and packaging.
5. **Learn from results.** Analytics snapshots feed a funnel diagnosis and lessons back into the writer.

## Main features

| Feature | Where |
|---|---|
| Idea discovery from YouTube outliers (views ≫ channel subscribers), scored on 8 topic criteria | `stages/ideas.py`, `stages/topics.py` |
| Web research with every quote verified against its page | `stages/research.py` |
| Research brief: claims with evidence levels, 3 story concepts, scored hooks, beat outline | `stages/brief.py` |
| Script writing and a bounded judge → rewrite loop with fact check and curiosity audit | `stages/script.py`, `stages/scorer.py` |
| Local narration (Kokoro, voice `bm_george`), pronunciations, measured pace | `stages/voice.py`, `niche.record_pace` |
| Footage: stock clips (Pixabay), explainer graphics, Google Flow AI clips with two relevance gates | `stages/assets.py`, `stages/graphics.py`, `stages/visual_plan.py` |
| ffmpeg render with animated labels, ducked music, -14 LUFS | `stages/render.py`, `media_tools.py` |
| QA, a 24-item quality checklist, a 100-point virality checklist with 8 mandatory gates | `stages/qa.py`, `stages/review.py`, `stages/virality.py`, `stages/evidence.py`, `stages/licensing.py` |
| Title plan (20 candidates) and thumbnail plan (5 concepts), A/B pairs | `stages/title_plan.py`, `stages/thumbnail_plan.py`, `stages/metadata.py` |
| Vertical Short cut from the finished video | `stages/shorts.py` |
| Gated, resumable upload (video, thumbnail, captions, Short) | `publishing.py`, `stages/upload.py` |
| Analytics snapshots, funnel diagnosis, lessons log, rubric calibration report | `stages/analytics.py` |
| Human approvals by CLI or Telegram buttons | `approvals.py`, `__main__.py` |

## Technology stack

| Layer | Technology |
|---|---|
| Language | Python 3.13 (project `.venv`), single package `ytauto`, no web server or frontend |
| LLM | Claude `claude-opus-5-5` via the Claude Code CLI in print mode (default, Pro/Max plan) or the Anthropic SDK (`anthropic>=2.3`); structured output through pydantic schemas |
| Storage | SQLite file `db/videos.sqlite` (4 tables) plus per-video folders `media/<id:05d>/` |
| Media | ffmpeg/ffprobe on PATH; Pillow; numpy; OpenCV + onnxruntime (optional depth parallax) |
| Speech | `kokoro-onnx` (TTS, local models in `models/kokoro/`); `faster-whisper` (speech check, `base.en`) |
| Google | YouTube Data API v3 (API key for research; OAuth for upload), YouTube Analytics API v2 |
| Other HTTP | Pixabay/Pexels/NASA/Wikimedia stock APIs, Telegram Bot API, ElevenLabs (optional), arbitrary research pages |
| Config | YAML (`config/settings.yaml`, `niche.yaml`, `scoring_rubric.yaml`), `.env` via python-dotenv |
| Tests | pytest, 203 test functions (262 collected with parametrisation), all offline |
| Manual tools | Google Flow (AI clips, made by hand from `ai_clips/NEEDED.md`), YouTube Studio |

## Key capabilities and properties

- **Idempotent scheduler model**: `python -m ytauto run` advances every video one stage and exits; safe on a
  30-minute Windows scheduled task. A file lock (`db/run.lock`) prevents two runs.
- **Dry run by default** (`DRY_RUN` unset or not `0`): every Claude call returns a canned answer, voice is a tone,
  visuals are title cards, upload writes `upload_plan.json`.
- **Caching by content**: narration, fact checks, footage reviews, title/thumbnail plans and clip checks are reused
  while their inputs' hashes are unchanged.
- **Bounded loops everywhere**: rewrites per run and per video, footage review rounds, prompt repairs, clip attempts,
  stage failures before pause.
- **Audit trail**: every status change is an event; every script version is kept; every Claude call is logged to
  `llm_times.jsonl` (no prompts); visual and script decisions go to JSONL logs per video.

## Current state (read-only check of `db/videos.sqlite`, 2026-11-13)

11 videos: 3 `SCHEDULED` (published), 1 `CLIPS_NEEDED`, 6 `IDEA_PROPOSED`, 1 `REJECTED`; 39 script versions,
152 events, 11 analytics snapshots.

## Documents in this folder

| File | Contents |
|---|---|
| [01_PROJECT_OVERVIEW.md](01_PROJECT_OVERVIEW.md) | This file |
| [02_PROJECT_STRUCTURE.md](02_PROJECT_STRUCTURE.md) | Directory tree and what each file is |
| [03_SYSTEM_ARCHITECTURE.md](03_SYSTEM_ARCHITECTURE.md) | Components, patterns, Mermaid architecture diagram |
| [04_EXECUTION_FLOWS.md](04_EXECUTION_FLOWS.md) | Every workflow traced, with sequence diagrams |
| [05_DATABASE_ARCHITECTURE.md](05_DATABASE_ARCHITECTURE.md) | Tables, JSON columns, lifecycle, file-based state |
| [06_API_AND_INTEGRATIONS.md](06_API_AND_INTEGRATIONS.md) | CLI surface and every external service |
| [07_DEPENDENCY_MAP.md](07_DEPENDENCY_MAP.md) | Module graph, cycles, packages, config coupling |
| [08_CONFIGURATION_GUIDE.md](08_CONFIGURATION_GUIDE.md) | Config files, env vars, dry run vs live |
| [09_TECHNICAL_DEBT_AND_RISKS.md](09_TECHNICAL_DEBT_AND_RISKS.md) | Findings P0-P3, confirmed vs potential |
| [10_AI_PROJECT_CONTEXT.md](10_AI_PROJECT_CONTEXT.md) | Rules, pitfalls and decisions for AI coding sessions |

The short entry point for an AI session is [AI_CONTEXT.md](../../AI_CONTEXT.md) in the project root.

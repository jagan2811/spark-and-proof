# 03. System architecture

Design detail that already lives in [ARCHITECTURE.md](../../ARCHITECTURE.md) (the script loop's states, counters and
stop reasons; the produce cache table; the defect → repair map) is linked, not repeated.

## Shape

A **single-process, batch-style state machine**. There is no server, queue, frontend or background worker. A video is
a row in SQLite whose `status` says what happens next; `python -m ytauto run` (scheduled every 30 minutes) walks the
rows by status and advances each one stage. Long work (the script loop, `produce`) runs to completion inside one run.
Humans move videos past three checkpoints with `approve` (CLI) or Telegram buttons.

```mermaid
flowchart TB
    subgraph Human["You"]
        CLI["CLI: python -m ytauto command"]
        TG["Telegram buttons"]
        FLOW["Google Flow (manual AI clips)"]
        STUDIO["YouTube Studio (CTR numbers, going public)"]
    end

    subgraph Core["ytauto core"]
        MAIN["__main__.py (argparse)"]
        PIPE["pipeline.py<br/>run_once / produce / publish"]
        APPR["approvals.py"]
        PUB["publishing.py<br/>decide() + fingerprint"]
        CFG["config.py + niche.py<br/>validated YAML"]
        LLMM["llm.py<br/>LLM.parse (schema-only)"]
        DBM["db.py<br/>Status + DB"]
    end

    subgraph Write["Planning and writing stages"]
        IDEAS["ideas + topics"]
        RES["research"]
        BRIEF["brief"]
        SCORER["scorer (judges, fact check,<br/>audit, rewrite loop)"]
        SCRIPT["script (writer prompts, line ids)"]
    end

    subgraph Produce["Production stages"]
        VOICE["voice + captions"]
        REAL["realign"]
        VIS["assets + graphics + visual_plan"]
        PACK["title_plan + thumbnail_plan + metadata + shorts"]
        REND["render + parallax + intro"]
        CHECK["qa + evidence + review + virality + licensing"]
    end

    subgraph After["After publish"]
        UP["upload"]
        AN["analytics"]
    end

    subgraph Ext["External"]
        CLAUDE["Claude (Claude Code CLI or API)"]
        YTD["YouTube Data API"]
        YTA["YouTube Analytics API"]
        STOCK["Pixabay / Pexels / NASA / Commons"]
        WEB["Research web pages"]
        TGAPI["Telegram Bot API"]
        TTS["Kokoro (local) / ElevenLabs"]
        FF["ffmpeg / ffprobe"]
        WHISPER["faster-whisper (local)"]
    end

    subgraph Store["State"]
        SQL[("db/videos.sqlite")]
        MEDIA[("media/id/ files")]
        DOCS[("config/style_guide.md<br/>docs/*_CHECKLIST.md<br/>docs/LESSONS.md")]
    end

    CLI --> MAIN
    TG --> TGAPI --> APPR
    MAIN --> PIPE & APPR
    PIPE --> IDEAS & RES & BRIEF & SCORER & VOICE & REAL & VIS & PACK & REND & CHECK & UP & AN
    SCORER --> SCRIPT
    APPR --> PUB
    UP --> PUB
    CHECK --> PUB
    IDEAS & RES & BRIEF & SCORER & SCRIPT & VIS & PACK & CHECK & AN --> LLMM --> CLAUDE
    RES --> WEB
    IDEAS & PACK --> YTD
    UP --> YTD
    AN --> YTA & YTD
    VIS --> STOCK
    VOICE --> TTS
    REND & CHECK & VIS --> FF
    CHECK --> WHISPER
    FLOW --> MEDIA
    PIPE & APPR & SCORER & IDEAS & AN --> DBM --> SQL
    Produce --> MEDIA
    CFG -.-> PIPE
    DOCS -.-> SCORER & CHECK & AN
```

## Components and responsibilities

| Component | Responsibility | Must not |
|---|---|---|
| `__main__.main` | Parse the command, build `Config`, `DB`, `LLM`; dispatch | Hold business rules (it delegates) |
| `pipeline.run_once` | One stage per video per status, failure streaks, analytics | Run twice at once (`single_run` lock) |
| `pipeline.produce` | Approved script → checked `final.mp4` → `READY_FOR_REVIEW` / `QA_FAILED` / `CLIPS_NEEDED` | Rewrite an approved script (unless `virality.auto_revise_rounds > 0`) |
| `pipeline.publish` | Upload when allowed, then the Short | Upload twice (`metadata.upload` steps are recorded) |
| `scorer.write_and_improve` | The only automatic script rewriter; bounded | Count a failed evaluation as a score |
| `publishing.decide` | The only publishing rule | Let a score override a gate |
| `approvals.approve` | The only human approval path | Be called by an LLM or by code paths other than the CLI/Telegram |
| `llm.LLM.parse` | Every Claude call; schema validation; network/malformed retries; dry-run fakes | Give tools to any call except research (web) and image reads |
| `db.DB` | Rows, events, versions, metrics | Change status without an event (`set_status` is one transaction) |
| `config.get_config` | Load + validate all config once (cached) | Start with invalid limits |

## Architectural patterns

- **Status-driven state machine** (`db.Status`, `Status.APPROVALS`, `pipeline.run_once`). See the status diagram in
  [04_EXECUTION_FLOWS.md](04_EXECUTION_FLOWS.md#status-machine).
- **Single gateway for the LLM** with **schema-constrained output** (`schemas.py`) and a **`fake=` callback per
  call** so the whole pipeline runs in dry-run mode.
- **Generate → evaluate → bounded repair** loops: script (scorer), footage (review rounds), packaging (3 rounds),
  AI prompts (Gate 1 repairs), AI clips (Gate 2 attempts).
- **Separation of judging and deciding**: LLM judges return scores and verdicts; code applies thresholds
  (`scorer.approval`, `visual_plan.decide`, `virality.consensus`, `publishing.decide`).
- **Content-hash caching** for expensive work (`script.voice_hash`, `claims_cache.json`, `tiles_clean.json`,
  title/thumbnail plan keys, clip SHA in `visual_plan.check_new_clips`).
- **Write-ahead records** for crash safety: `publishing.mark_render` ("rendering" → "done"), upload steps recorded
  one by one, narration timings saved before the next step.
- **Append-only history**: `script_versions`, `events`, `_review/*.jsonl`, files moved aside rather than deleted.
- **Config as data, validated at start-up**: tunables in YAML with range checks (`config.SETTING_LIMITS`,
  `niche.problems`, `config.rubric_problems`).
- **Docs as config**: `config/style_guide.md` and both checklists are runtime inputs.

## Security model

- Single user on a local Windows PC; no network listener. Authorisation for human checkpoints is "has shell access" or
  "is the configured Telegram chat" (`approvals.poll` checks `TELEGRAM_CHAT_ID`).
- Secrets: `.env` (API keys, bot token), `config/client_secret.json`, `config/token.json`; all git-ignored.
  `llm._parse_cli` strips `ANTHROPIC_API_KEY`/`ANTHROPIC_AUTH_TOKEN` from the CLI's environment so the subscription is
  used; the CLI runs in an empty temp dir with `--strict-mcp-config` and no tools.
- OAuth scopes: `youtube.upload`, `youtube.force-ssl`, `yt-analytics.readonly`.
- Untrusted input: research pages and stock metadata. The research prompt says page text is material, answers are
  schema-bound, quotes are checked in code, nothing from a page is executed.

## Error handling and recovery

| Mechanism | Where |
|---|---|
| Per-stage try/except; error noted as an event; other videos continue | `pipeline.run_once.attempt` |
| Pause after `pipeline.max_stage_failures` consecutive failures; `retry <id>` resets | `db.error_streak` |
| Network outage waited out up to 15 min; one retry on malformed JSON | `llm.LLM.parse`, `assets._get_waiting_out_outage` |
| Evaluation retries (`judge_retries`), then a failure that blocks approval | `scorer.attempt`, `virality._attempt` |
| Writer failure keeps the best version and stops the loop | `scorer.write_and_improve` |
| Upload resumes at the failed step | `upload.upload` + `pipeline.publish.record` |
| Render record blocks a stale `final.mp4` | `publishing.render_problem` |
| A failed Short never blocks the long video | `pipeline.produce`, `pipeline.publish` |
| Analytics failure never fails the run | end of `run_once` |
| Measurements that fail are recorded as errors, never as passes | `evidence.EvidenceError`, `virality` gates |

## Configuration and environments

There is one environment, switched by `DRY_RUN` (see [08_CONFIGURATION_GUIDE.md](08_CONFIGURATION_GUIDE.md)).
Tests force dry run and redirect the DB and media folder with `YTAUTO_DB` and `YTAUTO_MEDIA`.

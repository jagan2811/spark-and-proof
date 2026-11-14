# 06. APIs and integrations

There is no HTTP API, frontend or RPC. The internal interface is the CLI plus a few module-level functions that act as
contracts between stages. Everything external is called outbound.

## Internal interface: the CLI (`ytauto/__main__.py`)

| Command | Arguments | Allowed when | Effect |
|---|---|---|---|
| `ideas` | | any | creates `IDEA_PROPOSED` rows |
| `run` | | lock free | advances every video one stage, analytics |
| `status` | | any | lists videos + what each waits for |
| `show <id>` | | any | JSON dump + event history |
| `approve <id>` | `--title N --thumb N --accept-unsourced --accept-unevaluated` | statuses in `Status.APPROVALS` (+ `EVALUATION_FAILED` with flag) | next status; at final review records the approval fingerprint |
| `reject <id>` | `--note` | any | `REJECTED` |
| `improve <id>` | `--rounds 3 --patience 2 --force` | `SCRIPT_READY`, `SCRIPT_NEEDS_REVIEW`, `EVALUATION_FAILED`, `NEEDS_HUMAN`, `BRIEF_APPROVED` | more rewrite rounds |
| `rebrief <id>` | `--story` (required) | `IDEA_APPROVED`, `BRIEF_READY` | new brief, old kept |
| `research <id>` | | any | redo web research |
| `title <id> "<title>"` | | any | lock title (validated by `title_plan.title_problems`) |
| `retry <id>` | | `QA_FAILED` → re-render; else ends a failure streak | |
| `virality <id>` | | rendered | rescore, status unchanged |
| `studio <id>` | `--impressions --ctr` (required) | has `youtube_id` | store Studio numbers |
| `diagnose` | | any | funnel diagnosis of uploaded videos (`SCHEDULED`, `PUBLISHED`) |
| `calls` | `--video` | any | Claude calls by video and stage from `llm_times.jsonl` (read-only) |
| `performance <id>` | | published | collect + `performance.md` (+ lessons at 7d/28d) |
| `report` | `--snapshot` (default `7d`) | any | digest and rubric calibration |
| `credits <id>` | `--line --credits --outcome --note` | any (waits for a running `run`) | Flow credit ledger: record a generation, print what was spent |
| `auth-youtube` | | any | interactive OAuth, writes `config/token.json` |

### Stage contracts other code depends on

| Function | Contract |
|---|---|
| `llm.LLM.parse(system, prompt, schema, effort, fake, images=None, web=False) -> schema` | Validated pydantic object or `LLMError` |
| `publishing.decide(vir, gates, ignore_approval=False)` | `{"status": APPROVED|BLOCKED|NEEDS_HUMAN_REVIEW|NOT_SCORED|EVALUATION_ERROR, "reasons"}` |
| `publishing.require_publishable(cfg, video)` | returns decision or raises `PublishBlocked`; called inside every upload function |
| `scorer.approval(cfg, state) -> list[str]` | empty list = `SCRIPT_READY` |
| `virality.score(...)` / `virality.gates(...)` | `vir` dict with `status` SCORED/PRELIMINARY/EVALUATION_ERROR; gate dicts `{id, status PASS/FAIL/NEEDS_HUMAN_REVIEW/PENDING/ERROR, evidence, action}` |
| `script.voice_hash(script)` | 16-hex hash of narration, pace, pauses (and pronunciations) |
| `research.ensure(...)` | `{"text", "problems", "sources", "confirmed", "error"}` |
| `upload.upload(cfg, video, d, record)` | `(youtube_id, publish_at)`; calls `record(**step)` after each step |

## External services

| Service | Module | Auth | Calls | Data out | Data in | Failure handling |
|---|---|---|---|---|---|---|
| **Claude via Claude Code CLI** (default) | `llm._parse_cli` | `claude /login` (Pro/Max); API key env vars stripped | `claude -p --output-format json --json-schema ... --system-prompt-file <temp file> --model --effort --tools ... --strict-mcp-config --no-session-persistence`, prompt on stdin, cwd = empty temp dir | prompts (script, research, frames as image files) | `structured_output` JSON | 15-min timeout; network errors waited out 15 min; 1 retry on malformed; else `LLMError` |
| **Claude API** (`llm.provider: api`) | `llm._parse_api` | `ANTHROPIC_API_KEY` or `ant auth login` | `client.beta.messages.parse(output_format=schema, output_config.effort, betas=[server-side-fallback-2026-07-01], fallbacks="default", max_tokens=20000)` | same, images base64 | `parsed_output` | rate limit / status / connection → `LLMError`; refusals and max_tokens raise. No web tools: research refuses |
| **YouTube Data API v3** (research) | `ideas._get`, `title_plan.competition`, `shorts._measured` | `YOUTUBE_API_KEY` | `search.list` (100 units), `videos.list`, `channels.list` (1 unit) | search terms | public stats | ideas raise; competition errors stored per phrase |
| **YouTube Data API v3** (owner) | `upload`, `analytics.actual_publish`, `analytics.fetch` | OAuth (`youtube_auth`) | `videos.insert` (resumable), `thumbnails.set`, `captions.insert`, `videos.list` | video, thumbnail, SRT, metadata | ids, status | steps recorded; failure → stage error, resume next run |
| **YouTube Analytics API v2** | `analytics.fetch` | OAuth `yt-analytics.readonly` | `reports.query` (totals; impressions/CTR; traffic sources; retention) | video id, date range | rows | impressions/traffic/retention errors stored as unknown, never 0 |
| **Pixabay** (default) / **Pexels** | `assets.PixabaySource`, `PexelsSource` | `PIXABAY_API_KEY` / `PEXELS_API_KEY` | search videos/photos, download files | queries | JSON results, media files cached in `media/_stock` | rate-limit waits, outage waits, `DownloadError` skips a result |
| **NASA images**, **Wikimedia Commons** (optional `assets.extra_sources`) | `assets.NasaSource`, `CommonsSource` | none | search, download | queries | media | as above; Commons throttled (`WIKIMEDIA_GAP_S`) |
| **Research web pages** | `research.page_text` | none | `requests.get(url, timeout)`, redirects followed by hand; public addresses only (`research.not_public`) | URL from the model's answer | HTML text | unreachable / not checkable recorded per source |
| **Telegram Bot API** | `approvals._telegram` | `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` | `sendMessage`, `getUpdates`, `answerCallbackQuery` | checkpoint text | button presses | `raise_for_status` propagates; no-op without config |
| **ElevenLabs** (optional) | `voice._elevenlabs` | `ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID` | `POST /v1/text-to-speech/{voice}/with-timestamps` | section text | MP3 + character timings | raises |
| **Kokoro** (local) | `voice._kokoro` | none | `kokoro_onnx` with `models/kokoro/*` | line text (respelled) | audio | raises if models missing |
| **faster-whisper** (local) | `evidence.transcribe` | none (downloads `base.en` once) | transcription of `final.mp4` | audio | words + times | `TranscriptUnavailable` → narration "not verified", technical gate waits for you |
| **ffmpeg / ffprobe** (local) | `media_tools`, render, qa, evidence, assets, visual_plan, shorts, intro | none | subprocesses | files | files, measurements | `RuntimeError` with stderr tail; most calls have no timeout |
| **Depth Anything V2** ONNX (optional) | `parallax` | none | onnxruntime session | stills | depth maps | `available()` false → plain zoom |
| **Google Flow** | none (manual) | you | you make clips from `ai_clips/NEEDED.md` | prompts | `ai_clips/line_NNN.mp4` | Gate 2 checks each clip |

## Quotas and costs to keep in mind

- YouTube Data API: 10,000 units/day by default. `ideas` with `max_searches: 10` ≈ 1,000 units plus 1 per 50
  videos/channels; `title_plan.competition` 3 phrases × 100 units per plan; `shorts.hashtags` runs searches too.
  `videos.insert` is the most expensive call; check Google's current quota table rather than a number here.
  A quota error is recorded by `ytauto/quota.py` until the reset (about 08:00 UTC): research calls stop, uploads and
  Shorts wait, and the wait never counts towards a pause.
- Claude: README's "10–14 calls per video" predates the 2-3 judge runs, fact check, audit, footage batches,
  3 virality judges and scene cards; the real count is higher. Measure it from `llm_times.jsonl` (one line per call
  with duration, tokens and cost when reported).
- Unaudited API projects upload private only; going public is done in Studio (README "Going live").

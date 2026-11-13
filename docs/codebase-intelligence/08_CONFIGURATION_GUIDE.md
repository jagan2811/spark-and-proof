# 08. Configuration guide

Loaded once per process by `config.get_config()` (`lru_cache`), returned as a frozen `Config(settings, niche, rubric,
dry_run, db_path, media_dir, music_dir)`. Validation failures raise `ValueError` naming the file and every problem,
so the program does not start. Setting meanings and current values are in [WORKFLOW.md](../../WORKFLOW.md#settings-that-control-limits-configsettingsyaml);
this page covers where things live and how they behave.

## Files

| File | Validated by | Holds |
|---|---|---|
| `.env` (git-ignored; template `.env.example`) | `config.env()` on use | secrets, `DRY_RUN` |
| `config/settings.yaml` | `config.settings_problems` (`SETTING_LIMITS` ranges, required sections `llm, scoring, virality, review, render, upload`, `upload.privacy`, `criterion_minimums` 0-10 and naming real criteria) | `llm`, `scoring` (+`rules`, `blocking_rules`, `criterion_minimums`), `ideas`, `voice`, `virality`, `visuals`, `pipeline`, `review`, `assets` (+`exclude`), `render`, `upload`, `licensing` |
| `config/niche.yaml` | `niche.normalize` (fills defaults for older files) then `niche.problems` (brand name, pillar shares sum to 1.0, hook length vs seconds, evidence levels...) | channel identity and outro, positioning, audience, tone, 4 pillars with shares and search terms, pillar tie-break rules and distribution policy, discovery categories, topic scoring, storytelling framework, format (target 14 min, 10-18, 145 wpm, hook ≤ 40 words), research policy, evidence levels and wording, banned topics, editorial restrictions, medical policy, sensitive topics, packaging (title/thumbnail rules and scoring), Shorts, unverified market research |
| `config/scoring_rubric.yaml` | `config.rubric_problems` (positive weights summing to 100, a guide each) | 8 criteria: hook 15, storytelling 15, curiosity_retention 20, information_value 10, emotional_engagement 10, visual_storytelling 10, originality 10, payoff_ending 10 |
| `config/style_guide.md` | none | writing style injected into writer and judge prompts |
| `docs/VIRALITY_CHECKLIST.md` | `virality.checklist_problems` before every evaluation (IDs, points, gates with code checks) | 7 categories, items, 8 gates, tags |
| `docs/QUALITY_CHECKLIST.md` | none (names only) | 24 item names for `checklist.md` |
| `assets/music/licenses.json` | `licensing.check_music` | one entry per music track |
| `config/client_secret.json`, `config/token.json` | Google libraries | OAuth client and token |

## Environment variables

| Variable | Read in | Required | Effect |
|---|---|---|---|
| `DRY_RUN` | `config.get_config` | no | Live only when the value is `0` or `false`. Unset, empty or anything else = dry run |
| `YTAUTO_DB` | `config.get_config` | no | DB path (tests use a temp file) |
| `YTAUTO_MEDIA` | `config.get_config` | no | media folder (tests use a temp dir) |
| `ANTHROPIC_API_KEY` | anthropic SDK | only with `llm.provider: api` | Removed from the CLI's environment when provider is `claude_code` |
| `YOUTUBE_API_KEY` | ideas, title_plan, shorts | live `ideas` | Research searches; missing → `ideas` stops |
| `ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID` | voice | only with `voice.provider: elevenlabs` | |
| `PIXABAY_API_KEY` / `PEXELS_API_KEY` | assets sources (`key_env`) | the chosen `assets.provider` | |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | approvals | no | Both set → buttons and polling; else no-op |
| `PYTEST_CURRENT_TEST` | llm._log_time | set by pytest | Stops tests writing `llm_times.jsonl` |
| `YTAUTO_LLM_LOG` | llm._log_time, llm.call_summary | no | Another path for the call log (tests use a temp file) |
| `YTAUTO_LESSONS` | analytics.lessons_file | no | Another path for the lessons log (tests use a temp file) |
| `APPDATA` | llm.find_claude_cli | no | Locates the Claude desktop app's bundled CLI |

`.env` is loaded with `load_dotenv(ROOT/.env)`, which does not override variables already set in the process.
`.env.example` also lists `VULTR_API_KEY`, which no code reads. Its committed value was blanked on 2026-11-13
(AUD-01); a test keeps every template value empty except `DRY_RUN`.

Runtime state files beside the database (`db/`): `run.lock`, `telegram_offset.txt` (`approvals.offset_file`),
`youtube_quota.json` (`quota.py`, written only when YouTube reports a used-up quota). `YTAUTO_LESSONS` redirects the
lessons log (tests use a temp file).

## Dry run vs live

| Area | `DRY_RUN` (default) | Live (`DRY_RUN=0`) |
|---|---|---|
| Claude | `fake()` per call; `LLM` builds no client | CLI or API |
| Ideas | `_fake_signals` | YouTube search (needs key) |
| Voice | dummy tone | Kokoro / ElevenLabs |
| Stock | `cards` provider (title cards) | Pixabay etc. |
| Literal visuals, graphics, Gate 2, AI clip requests, pre-render checks, packaging redo, Shorts | skipped | run |
| Checklists | report only; a dry run reaches `READY_FOR_REVIEW` regardless | enforce |
| Approval at final review | recorded even when gates fail | refused unless gates pass |
| Upload | `upload_plan.json` | YouTube |
| Analytics | skipped | collected each run |
| Pace measurement | not stored | `media/narration_pace.json` |

## Runtime-derived settings

- **Narration pace**: `niche.word_targets` uses the measured words/minute from `media/narration_pace.json` once
  videos exist; otherwise `format.words_per_minute` (145).
- **Pillar mix**: `niche.distribution` reads the last `tracking_window` published videos from the DB.
- **Claude CLI path**: `llm.claude_cli` or auto-detected (PATH, `~/.local/bin`, newest desktop-app bundle).

## Changing configuration safely

1. Change values in YAML, never as constants in code; add a range to `config.SETTING_LIMITS` for any new numeric limit.
2. Run `.venv\Scripts\python -m pytest tests -q`; `test_settings_are_validated_and_the_shipped_file_is_valid` covers
   the shipped files.
3. Editing `docs/VIRALITY_CHECKLIST.md` changes its version hash: every stored evaluation becomes `NOT_SCORED` until
   `virality <id>` is run again, and existing approvals stop matching.
4. Editing `config/style_guide.md` changes every future script and judgement.
5. Changing `upload.*` (privacy, synthetic media, kids, category) changes the approval fingerprint: approved videos
   need approving again.
6. Record changed defaults in CHANGELOG.md's table.

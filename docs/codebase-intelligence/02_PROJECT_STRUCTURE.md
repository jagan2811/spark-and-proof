# 02. Project structure

Tracked files only, plus the git-ignored runtime folders that the code writes. Line counts are from 2026-11-13.

```
D:\Youtube_v2\
├── ytauto/                      the application (≈10,600 lines of Python)
│   ├── __main__.py      233     CLI: argparse subcommands, the only entry point
│   ├── pipeline.py      406     orchestrator: run_once (one stage per video), produce, publish, single_run lock
│   ├── db.py            218     SQLite schema, Status enum, WAITING hints, DB class
│   ├── config.py        124     loads + validates YAML and .env into a frozen Config
│   ├── niche.py         473     brand/format rules from niche.yaml: validation, prompt text, source checks, pillar mix, pace
│   ├── llm.py           238     the one Claude gateway: LLM.parse (CLI or API), retries, parallel_map, call log
│   ├── publishing.py    193     the one publishing rule: decide(), approval fingerprint, render record
│   ├── approvals.py      95     human checkpoints: approve/reject, Telegram notify + poll
│   ├── schemas.py       542     every pydantic model exchanged with Claude (68 classes)
│   ├── youtube_auth.py   47     OAuth token handling, youtube() and analytics() clients
│   ├── media_tools.py    49     ffmpeg/ffprobe runner, probe, duration, two-pass loudnorm
│   ├── log.py            14     JSONL event log: media/<id>/_review/script_log.jsonl
│   └── stages/
│       ├── ideas.py     224     YouTube outlier search → Claude idea slate → DB rows (IDEA_PROPOSED)
│       ├── topics.py    100     topic score (8 criteria), verdict, duplicate detection
│       ├── research.py  193     web research call (only call with web tools) + quote verification
│       ├── brief.py     174     brief (claims, concepts, hooks, outline), URL attachment, problems, unlinked claims
│       ├── script.py    358     writer prompts: write, revise_sections, improve, dramatize, revisualize, literal_visuals; line ids; voice_hash
│       ├── scorer.py   1195     judges, fact check, curiosity audit, packaging review, code rules, the bounded rewrite loop
│       ├── voice.py     173     Kokoro / ElevenLabs / dummy narration with word timings
│       ├── captions.py   57     SRT cues and chapter list
│       ├── realign.py   122     renumbers per-line files when line ids move
│       ├── graphics.py  266     explainer cards (equation, scale, counter, chain...) and abstract thumbnail backgrounds
│       ├── assets.py   1092     stock search planning, tag + vision vetting, downloads, licence registry, label overlays, shot picking
│       ├── visual_plan.py 425   Flow AI clips: video context, scene cards, Gate 1 (prompt) and Gate 2 (clip)
│       ├── flow_credits.py  108 Flow credit ledger per video (budget 800), renumbered with the lines by realign
│       ├── render.py    200     storyboard (≤5 s shots), per-shot clips in parallel, audio mix, final.mp4
│       ├── parallax.py   89     optional depth-based 3D motion on stills (Depth Anything V2 ONNX)
│       ├── intro.py      58     channel intro (assets/intro.mp4, used as is; built if missing)
│       ├── cta.py       158     call-to-action badge (Like / Comment / Subscribe), drawn on the shot clips
│       ├── qa.py         66     technical QA of final.mp4
│       ├── evidence.py  510     measured evidence for the virality judges: frames, black/frozen, loudness, speech vs script/captions
│       ├── review.py    334     footage review (contact sheets), final-frame review, thumbnail review, QUALITY_CHECKLIST items
│       ├── virality.py  806     VIRALITY_CHECKLIST parser, 3-judge majority scoring, 8 mandatory gates, rescore
│       ├── licensing.py 112     licence rows per asset and music track
│       ├── metadata.py  165     description, tags, thumbnail JPEGs with text scrim
│       ├── title_plan.py 292    20 scored titles, competition search, A/B titles
│       ├── thumbnail_plan.py 237 5 thumbnail concepts, mobile legibility check
│       ├── shorts.py    133     vertical Short cut + measured hashtags
│       └── analytics.py 377     snapshots, diagnosis, performance.md, lessons, weekly report
├── tests/
│   ├── test_pipeline.py   2296  136 tests: original suite, StubLLM, full dry run
│   └── test_architecture.py 1167 69 tests: loop limits, safeguards, research, line ids, visuals, growth
├── config/
│   ├── settings.yaml      149   runtime limits, models, providers, render, upload, licences (validated)
│   ├── niche.yaml         276   brand, positioning, audience, tone, pillars, storytelling, format, research policy, packaging (validated)
│   ├── scoring_rubric.yaml 29   8 script criteria with weights summing to 100 (validated)
│   ├── style_guide.md      92   writing style, injected into writer and judge prompts
│   ├── client_secret.json       GIT-IGNORED: Google OAuth desktop client
│   └── token.json               GIT-IGNORED: OAuth token (written by youtube_auth)
├── docs/
│   ├── VIRALITY_CHECKLIST.md    PARSED by virality.py (strict format)
│   ├── QUALITY_CHECKLIST.md     table rows read by review.write_report
│   ├── LESSONS.md               APPENDED by analytics; tail injected into prompts
│   ├── codebase-intelligence/   this documentation set
│   ├── research/video3_ai_math_proofs.md   hand-written dossier (historical)
│   ├── run_lowvram.bat          ComfyUI launcher for docs/GTX_LAPTOP_SETUP.md
│   └── *.md                     guides and dated reports (see CLAUDE.md doc map)
├── assets/      fonts (Poppins, Material Icons), intro.mp4 (built by branding/make_intro.py), intro_flow.mp4, music/ (README; licensed tracks + licenses.json, untracked)
├── branding/    make_branding.py (standalone banner/profile generator), PNGs, voice_samples/*.wav
├── .claude/     CLAUDE.md, settings.json (graphify hooks, ponytail plugin), skills/graphify/
├── requirements.txt, .env.example, .gitignore
├── README.md, ARCHITECTURE.md, WORKFLOW.md, CHANGELOG.md, AUDIT_REPORT.md, TEST_REPORT.md, SKILLS_GUIDE.md
├── CLAUDE.md, AI_CONTEXT.md
│
│   git-ignored runtime state:
├── .env                         secrets and DRY_RUN
├── db/          videos.sqlite, run.lock, telegram_offset.txt
├── media/       <id:05d>/ per video; _stock/ download cache; narration_pace.json
├── models/      kokoro/ (TTS), depth/ (parallax)
├── backups/     pre-audit copies of code, config and DB
└── llm_times.jsonl              one line per Claude call
```

## Per-video folder `media/<id:05d>/`

| File | Written by | Purpose |
|---|---|---|
| `research.json`, `research.md` | research.ensure | dossier, quote checks |
| `brief.json`, `brief.md` | brief.save | the plan you approve |
| `script_review.md` | scorer.write_review | scores, versions, why the loop stopped |
| `voice.mp3`, `voice_NN.mp3` | voice.synthesize | narration and per-section parts |
| `captions.srt` | captions.write_srt | captions shipped separately |
| `graphics.json` | graphics.plan | explainer cards per line, thumbnail symbol |
| `stock_plan.json` | assets._planning | search plan, reviews, label styles (cache) |
| `shot_NNN.jpg`, `label_NNN.png` | assets.make_shots | stills and label overlays per shot |
| `review_exclude.json` | pipeline.produce | stock results rejected for this video |
| `ai_clips/line_NNN.mp4`, `NEEDED.md`, `prompts.json`, `rejected/`, `unused/` | you (Flow), visual_plan, realign | AI clips and their provenance |
| `title_plan.json/.md`, `thumbnail_plan.json/.md` | title_plan, thumbnail_plan | scored candidates |
| `thumb_bg.jpg`, `thumb_custom.jpg`, `thumb_concept_<n>.jpg`, `thumb_1..3.jpg` | pipeline/metadata, you | thumbnail inputs and outputs |
| `final.mp4` | render.render | the video |
| `checklist.md`, `virality.md` | review, virality | evaluation reports |
| `short.mp4` | shorts.make | the Short |
| `upload_plan.json`, `upload_plan_short.json` | upload (dry run) | what would be uploaded |
| `performance.md` | analytics.review | post-publish review |
| `_review/` | many | caches and logs: `lines.json`, `footage_ok.json`, `tiles_clean.json`, `claims_cache.json`, `render.json`, `assets.json`, `visual_log.jsonl`, `script_log.jsonl`, `revision_plan_<n>.json`, `issues.json`, `shots.json`, `virality_revisions.txt`, `literal_visuals.done`, `brief_before_rebrief_<n>.json`, `flow_credits.json`, evidence frames |

## Files outside the package that code depends on

`config/style_guide.md`, `docs/VIRALITY_CHECKLIST.md`, `docs/QUALITY_CHECKLIST.md`, `docs/LESSONS.md`,
`assets/fonts/*`, `assets/intro.mp4` (rebuilt if missing), `assets/music/licenses.json`, `models/kokoro/*`,
`models/depth/*` (only with `render.parallax: true`).

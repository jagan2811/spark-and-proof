# 07. Dependency map

Derived with an AST pass over `ytauto/` (imports and `module.function(...)` calls), 2026-11-13.

## Layers

```mermaid
flowchart TD
    MAIN["__main__"] --> PIPE["pipeline"]
    MAIN --> APPR["approvals"]
    PIPE --> APPR
    PIPE --> STAGES
    APPR --> PUB["publishing"]
    subgraph STAGES["stages/*"]
      direction LR
      W["ideas · topics · research · brief · script · scorer"]
      P["voice · captions · realign · graphics · assets · visual_plan · render · parallax · intro"]
      C["qa · evidence · review · virality · licensing"]
      K["title_plan · thumbnail_plan · metadata · shorts"]
      O["upload · analytics · flow_credits"]
    end
    STAGES --> PUB
    STAGES --> LLM["llm"]
    STAGES --> NICHE["niche"]
    STAGES --> SCH["schemas"]
    STAGES --> MT["media_tools"]
    STAGES --> AUTH["youtube_auth"]
    PIPE --> DB["db"]
    STAGES --> DB
    LLM --> CFG["config"]
    NICHE --> CFG
    PUB --> CFG
    AUTH --> CFG
```

Leaf modules (no internal imports): `db`, `schemas`, `log`, `media_tools`, `quota` (config, lazily), `stages.captions` (schemas only),
`stages.realign` (schemas; flow_credits lazily), `stages.flow_credits`, `stages.licensing` (config only), `stages.qa`.

## Internal imports per module

| Module | Imports (internal) | Imported by |
|---|---|---|
| `__main__` | approvals, config, db, llm, pipeline, schemas, youtube_auth, stages (ideas, analytics, scorer, research, brief, title_plan, virality, flow_credits) | — |
| `pipeline` | approvals, config, db, llm, niche, publishing, schemas, 21 stages | `__main__` |
| `approvals` | config, db, publishing (lazy), stages.brief (lazy) | `__main__`, pipeline |
| `publishing` | config; schemas, stages.script, stages.virality (lazy) | approvals, pipeline, upload, virality |
| `config` | niche (lazy) | everything |
| `niche` | config, db (lazy) | config, pipeline, analytics, brief, ideas, metadata, research, scorer, script, title_plan, thumbnail_plan |
| `llm` | config | all stages that call Claude, pipeline, `__main__` |
| `stages.scorer` | log, niche, config, db, llm, schemas, analytics, brief, research, script; visual_plan (lazy) | pipeline, `__main__`, virality, title_plan, thumbnail_plan, research (lazy) |
| `stages.assets` | config, llm, media_tools, schemas; review, graphics (lazy) | pipeline, graphics, review, evidence, intro, metadata, shorts, virality |
| `stages.virality` | publishing, config, llm, schemas, assets, evidence, licensing, brief, scorer; render (lazy) | pipeline, publishing (lazy), `__main__` |
| `stages.review` | config, llm, media_tools, schemas, assets, parallax; render (lazy) | pipeline, assets (lazy) |
| `stages.script` | niche, config, llm, schemas; visual_plan (lazy) | pipeline, scorer, title_plan, thumbnail_plan, voice, publishing (lazy) |
| `stages.visual_plan` | config, llm, schemas; flow_credits (lazy) | pipeline, script (lazy), scorer (lazy) |
| `stages.analytics` | config, db, llm, niche, schemas, youtube_auth | pipeline, scorer, title_plan, `__main__` |
| `stages.title_plan` | config, llm, niche, analytics, ideas, scorer, script, schemas | pipeline, `__main__` |
| `stages.thumbnail_plan` | config, llm, niche, metadata, scorer, script, schemas | pipeline |
| `stages.evidence` | config, media_tools, assets, schemas | virality |
| `stages.render` | config, media_tools, parallax, schemas | pipeline, review (lazy), virality (lazy) |
| `stages.voice` | config, media_tools, intro, script, schemas | pipeline |
| `stages.shorts` | config, llm, media_tools, assets, ideas, schemas | pipeline |

## Circular dependencies

None fail at import time: every cycle is broken by an import inside a function.

| Cycle | Broken where |
|---|---|
| `config` ↔ `niche` | `config.get_config` imports niche lazily; `niche` imports config and db lazily |
| `publishing` ↔ `stages.virality` | `publishing.current_decision` imports virality lazily |
| `stages.scorer` ↔ `stages.research` | `research.ensure` imports `scorer.attempt` lazily |
| `stages.assets` ↔ `stages.graphics` | `assets.make_shots` imports graphics lazily (graphics needs `assets.LABEL_FONT`) |
| `stages.assets` ↔ `stages.review` | `assets.vet_candidates` imports `review.REVIEW_RULES_SHORT` lazily |

`stages.script` → `stages.visual_plan` and `stages.scorer` → `stages.visual_plan` are also lazy imports, but not
cycles (visual_plan imports neither).

Risk: moving any of these imports to module level creates an `ImportError` at start-up. Keep them local.

## Coupling hotspots

| Module | Why it is a hotspot |
|---|---|
| `pipeline.produce` (≈250 lines until 2026-11-13; now 99, with `_prepare`, `_package`, `_judge`, `_revise_or_fail` beside it) | One function with nested closures (`package`, `judge`, `revise_or_fail`, `save_review`) sharing mutable state (`meta`, `shots`, `credits`, `background`, `log`). Holds packaging, footage, judging, rendering, Shorts (AUDIT F22, open). |
| `stages/scorer.py` (1,195 lines) | Judges, fact check, audit, packaging review, code rules, rewrite loop and report in one module; imported by 6 modules; others call its private helpers (`virality` uses `scorer._numbered`). |
| `stages/assets.py` (1,092 lines) | Five stock sources, planning, vision vetting, downloads, licence registry, label rendering, shot picking; imported by 8 modules (fonts and `load_image` live here). |
| `stages/virality.py` (806 lines) | Checklist parser, judges, consensus, 8 gates, report, rescore; depends on 9 modules. |
| `metadata` JSON column | A shared, schemaless dict written by produce, approvals, publish, rescore, `studio`; readers across publishing, upload, analytics, review. Key renames break silently. |

## Shared utilities (reuse these)

| Need | Use |
|---|---|
| Call Claude | `llm.LLM.parse` with a `schemas` model and a `fake=` |
| Run several Claude calls at once | `llm.parallel_map(cfg, fn, items)` |
| Retry an evaluation and validate it | `scorer.attempt(cfg, name, fn, problems, retries=None)` (virality passes its own count) |
| ffmpeg / probe / duration / loudness | `media_tools` |
| Image open without file locks (Windows) | `assets.load_image`; fonts `assets.font` |
| Channel rules as prompt text | `niche.*_text`, `niche.style_guide` |
| Source/URL checks | `niche.has_link`, `niche.source_problems`, `niche.is_preprint` |
| Per-video folder | `cfg.video_dir(id)` (creates it) |
| Decision logging | `log.event(d, kind, **data)`; `visual_plan.log` |

## External packages

| Package (requirements.txt) | Used by | Notes |
|---|---|---|
| anthropic ≥2.3.0 | llm | also a private helper `anthropic.lib._parse._transform` with fallback |
| pydantic ≥2.7 | schemas, llm, scorer, virality | |
| pyyaml, python-dotenv | config | |
| requests | approvals, ideas, research, assets, voice | |
| pillow | assets, graphics, review, metadata, render, evidence, shorts, intro, thumbnail_plan, visual_plan, virality | |
| google-api-python-client, google-auth-oauthlib | youtube_auth, upload | `google.auth` comes transitively |
| opencv-python-headless | parallax | |
| kokoro-onnx | voice | pulls in onnxruntime and numpy |
| faster-whisper | evidence | optional at runtime (`TranscriptUnavailable`) |
| pytest | tests | |
| **numpy** (not listed) | render, evidence, parallax, voice | transitive only |
| **onnxruntime** (not listed) | parallax | transitive via kokoro-onnx |

All requirements use `>=` with no lock file, so a fresh install may pull newer major versions.

## Configuration dependencies

| Config | Read by |
|---|---|
| `settings.llm` | llm, every stage choosing an effort |
| `settings.scoring` (+ `rules`, `criterion_minimums`) | scorer, pipeline, review |
| `settings.virality` | pipeline, virality |
| `settings.review`, `pipeline` | pipeline |
| `settings.ideas` | ideas |
| `settings.voice` | voice, review (N1) |
| `settings.visuals` | visual_plan |
| `settings.assets`, `licensing` | assets, licensing |
| `settings.render` | render, assets, evidence, qa |
| `settings.upload` | upload, publishing.fingerprint, virality gates |
| `niche.yaml` (all) | niche → ideas, topics, brief, script, scorer, title/thumbnail plans, metadata, review, qa, shorts |
| `scoring_rubric.yaml` | scorer, analytics.report |
| `config/style_guide.md` | niche.style_guide → script, scorer |
| `docs/VIRALITY_CHECKLIST.md` | virality.load_checklist, publishing.current_decision |
| `docs/QUALITY_CHECKLIST.md` | review.write_report |
| `docs/LESSONS.md` | analytics.lessons_for_writer (→ brief, script) |

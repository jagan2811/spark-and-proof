# 05. Database architecture

SQLite file `db/videos.sqlite` (path overridable with `YTAUTO_DB`). Schema and all queries are in `ytauto/db.py`;
nothing else issues SQL. Verified against the live file on 2026-11-13 (read-only): the four tables and three named
indexes below exist exactly as declared; `PRAGMA foreign_keys` = 0; journal mode `delete`.

## Tables

```mermaid
erDiagram
    videos ||--o{ script_versions : "video_id"
    videos ||--o{ metrics : "video_id"
    videos ||--o{ events : "video_id (no FK declared)"
    videos {
        INTEGER id PK
        TEXT status "db.Status value, indexed"
        TEXT pillar
        TEXT title
        TEXT premise
        TEXT idea "JSON"
        REAL outlier_ratio
        TEXT script "JSON: current best Script"
        REAL script_score
        TEXT score_card "JSON"
        TEXT timings "JSON"
        TEXT metadata "JSON"
        TEXT qa "JSON"
        TEXT youtube_id
        TEXT publish_at "ISO 8601 UTC"
        TEXT created_at
        TEXT updated_at
    }
    script_versions {
        INTEGER id PK
        INTEGER video_id FK
        INTEGER version "COUNT+1 per video"
        TEXT script "JSON"
        REAL score
        TEXT score_card "JSON incl. label, kept, why"
        TEXT created_at
    }
    metrics {
        INTEGER id PK
        INTEGER video_id FK
        TEXT snapshot "6h|24h|48h|7d|28d"
        TEXT data "JSON"
        TEXT collected_at
    }
    events {
        INTEGER id PK
        INTEGER video_id
        TEXT from_status
        TEXT to_status
        TEXT note
        TEXT at
    }
```

| Table | Constraints and indexes | Writers | Readers |
|---|---|---|---|
| `videos` | PK; `idx_videos_status(status)` | `create_video` (ideas.propose), `update` (many), `set_status` | everything |
| `script_versions` | PK; FK declared (not enforced); `idx_script_versions_video` | `add_script_version` (scorer.write_and_improve/_record, pipeline.revise_or_fail) | `rewrite_count`, `report` |
| `metrics` | PK; `UNIQUE(video_id, snapshot)` (autoindex); FK declared | `save_metrics` (INSERT OR REPLACE) | `metrics`, analytics review/diagnose/report, `lessons_for_writer` |
| `events` | PK; `idx_events_video`; no FK | `_event` via `create_video`, `set_status`, `note` | `events`, `error_streak`, `show` |

`metrics.snapshot` names are those of `analytics.SNAPSHOTS` (6h, 24h, 48h, 7d, 28d). Since 2026-11-13 each
snapshot's JSON also holds `collected_late` and `window_end` (older rows lack them).

## JSON columns (`db.JSON_FIELDS`: idea, script, score_card, timings, metadata, qa)

Encoded on write by `create_video`/`update`, decoded by `_decode`. Shapes:

| Column | Main keys | Set by |
|---|---|---|
| `idea` | `IdeaProposal` fields (working_title, premise, central_question, pillar, signal_video_ids, ...), `signals` (outlier list, may include `research_dossier`), `topic_score`, `pillar_note`, `chosen_title` | ideas.propose; `title` command |
| `script` | `schemas.Script`: title, thumbnail_text, sections[heading, lines[id, narration, visual, label, pace, pause_after]], sources, pronunciations | scorer, pipeline (ensure_ids, literal_visuals, revisualize) |
| `score_card` | `Judgement` (scores per criterion, disputed, summary) + structural_issues, blocking_structure, curiosity, claims, retention, packaging, topic_potential, failures, approval, `loop` | scorer.write_and_improve |
| `timings` | duration, words[{w,start,end}], lines[{start,end,...}], script_sha | pipeline.produce (voice) |
| `metadata` | titles, chosen_title, description, tags, hashtags, thumbnails, thumbnail_texts, thumbnail_concepts, thumbnail_mobile, ab_pairs, chosen_thumbnail, short, short_hashtags, checklist, virality (+gates, render_id, checklist_version), virality_history, approval, upload{video_id, publish_at, thumbnail, captions}, studio | produce.judge, approvals, publish, rescore, `studio` |
| `qa` | passed, checks[{name, ok, detail}] | produce.judge |

## Write semantics

- `update(**fields)` builds `UPDATE videos SET k = ?` from keyword names (internal callers only) and commits.
- `set_status` writes the status and its event in one transaction (rollback on failure); since 2026-11-13
  `create_video` does the same for the row and its "created" event.
- `note` adds an event with `from_status = to_status` (errors, manual notes). `error_streak` counts the trailing
  events whose note starts with `"<label> error:"`.
- `add_script_version` numbers versions with `COUNT(*)+1`; no unique constraint on `(video_id, version)`.
- Connection: one per process, `timeout=30` (waits while another command holds the file), `row_factory=Row`.
  The schema script runs on every connect (`CREATE ... IF NOT EXISTS`). No migration framework.

## Data lifecycle

1. **Created** by `ideas` as `IDEA_PROPOSED` with the idea JSON.
2. **Enriched** stage by stage (statuses end at `SCHEDULED` → `PUBLISHED`; readers use `db.UPLOADED` for both): `script*` columns by the script loop, `timings` by narration, `metadata`/`qa` by
   produce, `youtube_id`/`publish_at` by upload (`publish_at` rewritten by analytics if made public early).
3. **History** accumulates: one `events` row per change and note, one `script_versions` row per evaluated version.
4. **Measured** after upload: one `metrics` row per snapshot.
5. **Never deleted**: there is no delete path in code. `REJECTED` rows stay (they count as existing titles for
   duplicate detection).

## State outside the database

The DB holds the decision state; large or per-line artefacts live in `media/<id>/` (see
[02_PROJECT_STRUCTURE.md](02_PROJECT_STRUCTURE.md#per-video-folder-mediaid05d)). Consistency between them relies on:

| Link | Mechanism |
|---|---|
| Narration ↔ script | `timings.script_sha` = `script.voice_hash(script)` |
| `final.mp4` ↔ script | `_review/render.json` `{status, script_sha}` (`publishing.render_problem`) |
| Evaluation ↔ render | `metadata.virality.render_id` = SHA-256 prefix of `final.mp4` |
| Evaluation ↔ checklist | `metadata.virality.checklist_version` = SHA-1 (12 hex) of the text of `docs/VIRALITY_CHECKLIST.md`, so any edit to that file, even a typo fix, invalidates every stored evaluation |
| Approval ↔ content | `metadata.approval.fingerprint` |
| Per-line files ↔ lines | `_review/lines.json` ids, `realign.run` |

Other shared files: `media/narration_pace.json` (last 20 measured paces), `media/_stock/` (download cache),
`db/telegram_offset.txt`, `db/run.lock`, `llm_times.jsonl`.

## Rules for changing the schema

Additive only: new tables or nullable columns with `CREATE ... IF NOT EXISTS` / guarded `ALTER TABLE ADD COLUMN` in
`db.SCHEMA`/`DB.__init__`. Before any change: grep every reader of the column (including JSON keys, which are read all
over `stages/`), back up `db/videos.sqlite` to `backups/`, add a test with a temporary DB, and record the change and its
undo in CHANGELOG.md (the 2026-11-11 index change is the precedent).

# Issue tracker

From the 2026-11-13 audit ([PROJECT_AUDIT_REPORT.md](PROJECT_AUDIT_REPORT.md)). Statuses: Open, In Progress, Fixed,
Verified (fixed and proven by a passing test or the full suite), Accepted Risk. Tests live in
`tests/test_audit_2026_11_13.py` unless named otherwise. Update the row when an issue moves. The order and steps for
the open items are in [ACTION_PLAN.md](ACTION_PLAN.md).

| ID | Pri | Description | Status | Files affected | Fix details | Regression test |
|---|---|---|---|---|---|---|
| AUD-01 | P0 | Secret value committed in `.env.example` | Verified (template); **key rotation pending (you)** | `.env.example` | Value blanked; key name kept | `test_the_env_template_holds_no_values` |
| AUD-02 | P2 | Late analytics snapshots stored with later data under an earlier label | Verified | `stages/analytics.py` | Window ends at the snapshot's own age when > 6 h late; no live counts then; `collected_late`, `window_end` stored; `report` tolerates missing views | `test_late_snapshots_are_measured_at_their_own_age`, `test_an_on_time_snapshot_still_uses_live_counts` |
| AUD-03 | P2 | Telegram failure stopped the run / failed a successful stage / replayed presses | Verified | `pipeline.py`, `approvals.py`, `__main__.py` | `approvals.try_notify`; `poll` guarded in `run_once`; offset saved per update; failed acknowledgement logged | `test_a_messaging_failure_does_not_stop_the_run`, `test_a_failed_update_does_not_stop_later_updates_or_replay_them` |
| AUD-04 | P2 | Failed title/thumbnail plan cached as final | Verified | `stages/title_plan.py`, `stages/thumbnail_plan.py` | Error results never served from cache | `test_a_failed_title_plan_is_retried_not_served_from_cache`, `test_a_failed_thumbnail_plan_is_retried_not_served_from_cache`, `test_a_good_title_plan_is_still_cached` |
| AUD-05 | P3 | `report` crashed on a snapshot without watch percentage | Verified | `stages/analytics.py` | Such snapshots left out of the correlation; views sort/median tolerate `None` | `test_report_skips_snapshots_without_watch_data` |
| AUD-06 | P3 | Studio CTR never reached the writer or title planner | Verified | `stages/analytics.py` | `performance_patterns` prefers `metadata.studio`, like `diagnose` | `test_studio_ctr_reaches_the_writer_and_the_title_planner` |
| AUD-07 | P2 | No timeout on ffmpeg/ffprobe while holding the run lock | Verified (`media_tools.run`); Fixed (other sites, reviewed + full suite) | `media_tools.py`, `stages/evidence.py`, `stages/qa.py`, `stages/assets.py` | `TIMEOUT_S` = 2 h; timeouts become stage errors / failed measurements | `test_a_hung_ffmpeg_becomes_a_clear_error` |
| AUD-08 | P3 | Video row and its "created" event in two commits | Verified | `db.py` | One transaction with rollback | `test_a_new_video_and_its_created_event_are_one_transaction` |
| AUD-09 | P3 | Unknown ids crashed `retry`, `show`, `reject`, `performance` | Verified | `__main__.py` | Clear `SystemExit` messages | `test_unknown_video_ids_give_a_message_not_a_traceback` (6 cases) |
| AUD-10 | P3 | Gate 2 could judge a rejected clip's stale frames; frame timeout escaped | Verified | `stages/visual_plan.py` | Old frame deleted before extraction; per-frame timeout handled | `test_a_remade_clip_is_never_judged_on_the_old_clips_frames` |
| AUD-11 | P3 | `numpy`, `onnxruntime` imported but undeclared | Fixed | `requirements.txt` | Declared with lower bounds met by the installed versions | full suite |
| AUD-12 | P3 | Wrong snapshot names in schema comment | Fixed | `db.py` | Comment corrected | n/a (comment) |
| AUD-13 | P2 | `metadata` JSON lost updates when a command runs during `run` | Verified | `ytauto/__main__.py` | Writing commands (`approve`, `reject`, `improve`, `rebrief`, `research`, `title`, `retry`, `virality`, `studio`, `performance`, `credits`) take `db/run.lock` and refuse while a run works; read-only ones don't | `test_a_writing_command_refuses_while_a_run_holds_the_lock`, `test_read_only_commands_never_wait_for_the_lock` |
| AUD-14 | P2 | `pipeline.produce` monolith (F22) | Open | `pipeline.py` | Split into steps, tests first | none yet |
| AUD-15 | P2 | Retries multiply (F25); packaging regenerates per round (F26) | Open | `scorer.py`, `llm.py`, `pipeline.py` | Count attempts; cache metadata per (script, feedback) | none yet |
| AUD-16 | P2 | Unbounded influence of `docs/LESSONS.md` on prompts (F40) | Open | `stages/analytics.py` | Curate or cap and date-weight | none yet |
| AUD-17 | P3 | Large modules, cross-module private use, duplicate retry helpers | Open | scorer, virality, assets | Consolidate `attempt`; expose `scorer._numbered` publicly | none yet |
| AUD-18 | P3 | Dead code and unused imports (listed in the report) | Open | media_tools, script, virality, evidence, parallax, assets, ideas, graphics, db | Remove with the next change to each file | static pass |
| AUD-19 | P3 | FKs not enforced; version = COUNT+1 | Accepted Risk | `db.py` | — | — |
| AUD-20 | P4 | Non-private `upload.privacy` validates but can never publish | Accepted Risk | `config.py`, `virality.gate_settings` | — | — |
| AUD-21 | P3 | Research fetch has no private-address filter | Open | `stages/research.py` | Allow http(s) to public hosts only | none yet |
| AUD-22 | P3 | CLI argv length limit on Windows (≈19k of 32,767 used) | Open | `llm.py` | Pass the system prompt via a file or stdin | none yet |
| AUD-23 | P3 | Thresholds hard-coded | Open | review, analytics, render, llm, flow_credits | Move to settings with ranges | none yet |
| AUD-24 | P3 | Failed Short upload never retried | Verified | `ytauto/pipeline.py` | `run_once` retries it as stage `short` while the video is ≥ 30 min from publishing (paused after 3 failures); after that, one note asks you to upload `short.mp4` | `test_a_failed_short_is_uploaded_on_a_later_run_exactly_once`, `test_a_short_too_late_for_its_video_is_left_to_you_once` |
| AUD-25 | P3 | No quota backoff (F29) | Open | ideas, title_plan, upload | Recognise quota errors; retry after reset | none yet |
| AUD-26 | P3 | No status after `SCHEDULED` (F30, F39) | Open | `db.py`, `niche.py` | Add `PUBLISHED` set by `actual_publish` | none yet |
| AUD-27 | P3 | Untested paths (llm parsing, auth, render/narration/research failures) | Open | `tests/` | Add focused tests | — |
| AUD-28 | P4 | graphify hooks configured, tool missing | Open | `.claude/settings.json` | Install graphify or remove the hooks | — |
| AUD-29 | P3 | Parallax `Popen` without timeout | Verified | `stages/render.py` | Watchdog kills ffmpeg after `media_tools.TIMEOUT_S`; stderr read on a thread; a stopped ffmpeg is judged by its exit code | `test_a_stuck_parallax_render_is_stopped` (hang and normal) |
| AUD-30 | P4 | Tests can reach the real `docs/LESSONS.md` | Verified | `stages/analytics.py`, `tests/test_pipeline.py` | `analytics.lessons_file()` honours `YTAUTO_LESSONS`; the test fixture points it at a temp file | `test_lessons_go_to_the_configured_log_not_the_real_one` |
| AUD-31 | P3 | Telegram offset path ignores `YTAUTO_DB` | Verified | `ytauto/approvals.py`, `ytauto/db.py` | `approvals.offset_file(db)` beside the database (`DB.path`); same `db/` folder in production | `test_a_failed_update_does_not_stop_later_updates_or_replay_them` |
| AUD-32 | P4 | By-design behaviours (checklist hash, preview vetting skip) | Accepted Risk | virality, assets | — | — |

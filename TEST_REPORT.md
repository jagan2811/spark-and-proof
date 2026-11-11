# Test report

Date: 2026-11-11.

## Result

```
D:\Youtube\.venv\Scripts\python.exe -m pytest tests -q
259 passed
```

- 192 tests in `tests/test_pipeline.py` (existing; 3 updated to the new rules).
- 66 new tests in `tests/test_architecture.py`, and 1 new test in `tests/test_pipeline.py`.
- 0 failures, 0 skipped.

**No test used real credits or reached YouTube.** The suite runs with `DRY_RUN=1` and a temporary database and
media folder. Claude is a stub (`StubLLM`), YouTube is a fake client (`FakeYouTube`), and the call log is not
written during tests. No video was uploaded, changed or deleted by any test.

## Tests added

### Script improvement loop

| Test | Shows that |
|---|---|
| `test_a_script_that_passes_is_never_rewritten` | A script at 70 with every criterion at 7 gets 0 writer calls |
| `test_a_script_that_fails_then_passes_takes_one_round` | One failing criterion: 1 round, then approved |
| `test_the_loop_stops_at_the_round_limit_and_asks_a_human` | Even when every rewrite is a real gain, exactly 3 rounds run, then `NEEDS_HUMAN` |
| `test_a_rewrite_that_does_not_improve_is_rejected_and_the_best_version_kept` | No gain: rejected; the first draft survives |
| `test_a_rewrite_that_regresses_is_rejected` | A lower score is rejected; a higher total with the hook at 4 is rejected too |
| `test_rewrites_cannot_loop_for_ever_within_a_run_or_across_runs` | `improve` run 6 times with a limit of 5: writer calls are 3, 2, 0, 0, 0, 0 |
| `test_every_issue_goes_to_the_writer_in_one_plan_blocking_first` | One writer request per round holds every issue; an 8 is left out; the saved plan has every field |
| `test_a_critical_criterion_under_seven_blocks_whatever_the_total` | Hook at 6 blocks a script scoring over 70; a non-critical 5 does not |
| `test_issues_are_tracked_as_resolved_unresolved_new_and_reopened` | The ledger, and that an issue keeps its id when lines and scores move |
| `test_a_failed_judge_is_never_a_score_and_stops_the_loop` | A judge error gives no score, no rewrite, `NEEDS_HUMAN` |
| `test_a_failed_writer_keeps_the_best_version_for_a_human` | A writer error keeps the draft and its score |
| `test_every_version_is_kept_with_its_verdict` | Accepted and rejected versions are both stored with label, verdict and reason |

### Configuration

| Test | Shows that |
|---|---|
| `test_settings_are_validated_and_the_shipped_file_is_valid` | The shipped file passes; wrong types, a zero limit and a bad privacy value are named |

### Pipeline safeguards

| Test | Shows that |
|---|---|
| `test_a_failed_upload_step_resumes_without_uploading_the_video_twice` | Thumbnail fails after the video is up: the next run sends only thumbnail and captions |
| `test_a_stage_that_keeps_failing_is_paused_until_retry` | 4 runs, limit 2: 2 attempts, 2 "paused"; a retry note resets it |
| `test_only_one_run_at_a_time` | A second run gets no lock; the lock is free again afterwards |
| `test_a_short_of_the_wrong_length_is_rejected` | A 557 s picture on a 52 s Short raises and deletes the file |
| `test_a_render_that_did_not_finish_or_is_of_another_script_cannot_be_published` | Both cases block approval and upload; an old render with no record is accepted as it was |
| `test_status_and_its_event_are_written_together` | If the event fails, the status change is rolled back |
| `test_no_test_can_reach_youtube_or_claude` | The suite's config has no live clients |

### Existing tests changed

| Test | Change |
|---|---|
| `test_rewrites_that_regress_are_rejected` | Hook 7 to 4 with a higher total is now rejected (it was kept) |
| `test_fixes_follow_priority_and_leave_publishable_criteria_alone` (was `..._include_8s`) | Criteria at 8 no longer get fixes |
| `test_ai_clip_replaces_stock_for_its_line_and_holds_past_its_end` | A short clip plays slowly across its line (it held its last frame) |

## The requested scenarios

### Script improvement

| # | Scenario | Covered by |
|---|---|---|
| 1 | Passes on first evaluation | new test |
| 2 | Fails, passes after one rewrite | new test |
| 3 | Fails after three rewrites | new test |
| 4 | Rewrite gives no improvement | new test |
| 5 | Rewrite causes regression | new test |
| 6 | Judge feedback conflicts | existing `test_judge_disagreement_is_flagged_with_a_tiebreak_and_median_fix` |
| 7 | Judge API fails | new test |
| 8 | Writer API fails | new test |
| 9 | Invalid judge response | existing `test_invalid_or_incomplete_judge_answers_are_failures` |
| 10 | Empty script | existing `test_empty_scripts_and_sections_give_errors_not_exceptions` |
| 11 | Missing sections | existing (same test) |
| 12 | Missing factual evidence | existing: no evidence is a failure that blocks approval |
| 13 | Resolved issues reappear | new ledger test (tracked as "reopened") |
| 14 | Rewriting one section damages another | partly: only targeted sections are rewritten, and `compare` rejects new mandatory, factual, length and critical-criterion damage. **Not tested:** a rewrite that silently drops a fact from the section it was asked to change |

### Pipeline

| # | Scenario | Covered by |
|---|---|---|
| 1 | Successful complete run | existing `test_full_dry_run` |
| 2 | Failure during research | **not tested directly**; the generic stage-failure path is (pause after repeats) |
| 3 | Failure during script generation | new writer-failure test |
| 4 | Failure during narration | **not tested** |
| 5 | Failure during Flow generation | not applicable: Flow is a manual step; missing clips stop the run with `NEEDED.md` (existing tests) |
| 6 | Failure during rendering | new render-record test (the stale file is blocked); the ffmpeg failure itself is not simulated |
| 7 | Failure during QC | existing checklist and gate tests |
| 8 | Failure during upload | new upload-resume test |
| 9 | Recovery after interruption | partly: narration reuse, upload resume and the render record are tested; a kill in the middle of footage selection is not |
| 10 | Duplicate job execution | new lock test |
| 11 | Missing assets | existing (`uncovered_lines`, Flow requests) |
| 12 | Invalid configuration | new settings test; existing rubric and niche validation tests |
| 13 | Database failure | new transaction test |
| 14 | DRY_RUN behaviour | existing `test_full_dry_run` and the upload-plan tests |

## Checked by hand on real data (not automated)

| Check | Result |
|---|---|
| The checks before the render on video #3 | About 30 minutes before, about 4 minutes after |
| A full run of video #3 to `READY_FOR_REVIEW` | Passed every gate; virality 82 on the finished video |
| Slow-play of a Flow clip (`line_023`, 0.49x) | Two 3.8 s shots, 114 frames each, no frozen frames reported by QA |
| The fixed Short cut | 52.0 s of picture, 51.9 s of sound (was 557.5 s of picture) |
| The live database after the changes | Opens; all 6 videos keep their status |

## Second pass

| Test | Shows that |
|---|---|
| `test_three_judges_decide_by_majority_and_only_a_tie_is_contested` | 2-1 is a decision; a tie is contested |
| `test_with_three_judges_one_dissent_is_outvoted_not_escalated` | One dissent on a critical item no longer blocks; two against still fail it |
| `test_live_ideas_never_use_the_sample_signals` | No API key in a live run stops with the reason |
| `test_hidden_subscriber_counts_are_not_outliers` | A hidden-count channel is skipped; a real outlier is kept |
| `test_a_peer_reviewed_paper_with_an_arxiv_link_is_not_a_preprint` | A NeurIPS paper on arXiv is peer-reviewed; a bare arXiv link is a preprint |
| `test_research_urls_attach_only_to_the_publication_named` | "AP" does not match "Apple" |
| `test_a_video_made_public_early_is_measured_from_when_it_went_out` | Still private: nothing changes; public: the real time is used |

Two existing tests now set `virality.judge_runs` explicitly, since the default changed from 2 to 3.

## Research stage

| Test | Shows that |
|---|---|
| `test_quotes_are_checked_against_the_page` | A real quote is confirmed; one changed number is not; a blocked page or a PDF is flagged, not trusted; footnote marks are ignored |
| `test_research_flows_into_the_brief_and_the_fact_check` | One research call with web tools, saved and reused; the brief gets the URL; the fact check sees the checked quote |
| `test_research_problems_are_named` | A source without a URL, a finding citing a missing source, and a misquote are each reported |
| `test_web_tools_are_given_only_to_the_research_call` | The research call gets WebSearch and WebFetch; a normal call gets no tools; the API provider refuses web research |
| `test_the_brief_stage_runs_research_first` | A run on an approved idea writes research.md before the brief |

No test fetches a real page or searches the web: page fetches and the Claude call are faked.

## Stable line ids

| Test | Shows that |
|---|---|
| `test_rewrites_keep_the_ids_of_the_lines_they_came_from` | Unchanged and edited lines keep their ids, a new line gets a new one, a cut id disappears, model-supplied ids are ignored |
| `test_cutting_a_line_moves_every_per_line_file_with_its_line` | Clips, prompts, cards and passed footage all follow their lines; the cut line's clip and prompt are kept in `unused/` |
| `test_moving_lines_cannot_overwrite_a_clip` | Two lines swapping places swap their clips without one overwriting the other |
| `test_production_renumbers_before_anything_else` | Production gives old scripts ids once, then renumbers before narration |

Checked on a copy of video #3's real folder with two lines cut: all 35 remaining clips and all 19 cards followed their
lines; the two cut lines' clips went to `unused/`. The database and the real folder were not touched.

## Writing upgrade

Seven tests; the full mapping to the requested scenarios is in `docs/WRITING_UPGRADE.md`, section 6.

## Script-aware visuals

19 tests; the mapping to the requested cases is in `docs/VISUALS.md`. A live run on five real lines of video #3 is
described there too.

## Growth audit

| Test | Shows that |
|---|---|
| `test_missing_analytics_are_unknown_not_zero` | An empty report and a refused CTR request are stored as unknown, never 0 |
| `test_the_diagnosis_uses_evidence_and_refuses_to_conclude_on_tiny_samples` | Video #1's real numbers give distribution, opening and storytelling; 40 views, 3 hours or 400 impressions are named as too little to judge |
| `test_a_studio_number_is_used_for_ctr_and_never_zero` | Recorded Studio numbers are used and raise confidence |
| `test_shorts_are_not_demand_for_a_documentary_and_one_channel_is_not_enough` | A 50-second Short is not a signal; one channel is `thin_demand`; two channels can be recommended |
| `test_a_low_ctr_on_enough_impressions_names_packaging` | Video #1's real Studio numbers name packaging; 6.5% doesn't |
| `test_thumbnails_are_not_dimmed_and_shade_only_behind_bright_text_areas` | Full brightness kept; shade only behind bright text areas |
| `test_the_roadmap_line_is_banned_and_no_longer_asked_for` | Video #2's real roadmap line is caught; the framework no longer asks for it |

All analytics calls in tests are stubs. The diagnosis was also run on live data for the audit (read-only).

## Not verified

- **The research stage has not run live yet.** Web search quality, how many sources it finds, how many quotes match
  their pages, and the Claude usage it costs are unknown until the first real run.

- **No live run has exercised the new script loop.** Its limits are proven with stubs. The first real script written
  after this change (video #4) is the first live test.
- **The upload-resume path has not failed for real.** It is tested with a fake YouTube client.
- **Parallel Claude calls and Pro usage limits.** Three calls at once worked on video #3; the behaviour at a usage
  limit is the existing retry path and was not triggered.

## Needs real credentials (run by you, never by the suite)

- `auth-youtube` sign-in.
- An upload with a forced failure after the video step, to see the resume on YouTube itself.

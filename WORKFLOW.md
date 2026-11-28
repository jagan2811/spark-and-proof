# Workflow

What to run, in order, and what each setting does. For how it works inside, see [ARCHITECTURE.md](ARCHITECTURE.md).

All commands use the project's own Python:

```
D:\Youtube\.venv\Scripts\python.exe -m ytauto <command>
```

Set `DRY_RUN=0` for real work. Without it everything is a rehearsal with placeholder voice and visuals, and nothing
is uploaded.

## One video, start to finish

| Step | Command | What happens | Then |
|---|---|---|---|
| 1 | `ideas` | Proposes ideas with a topic score | `approve <id>` the one you want |
| 2 | `run` | Researches the topic on the web (`research.md`), then writes the brief (`brief.md`) | Read both, `approve <id>` |
| 3 | `run` | Writes the script and runs the bounded improvement loop | Read `script_review.md`, `approve <id>` |
| 4 | `run` | Narration, footage, checks, render, checks again | Watch `final.mp4`, `approve <id>` |
| 5 | `run` | Uploads private, scheduled for the next weekly slot (Saturday 15:00 UTC), adds it to its playlist; the Short follows 3 days later | In YouTube Studio: Test & compare with the thumbnail variants, an end screen over the last 20 s, and once it is public, post and pin the comment from `show <id>` (`metadata.pinned_comment`) |

Only one `run` works at a time. A second one exits at once and says so.

While a `run` is working, commands that change a video (`approve`, `reject`, `improve`, `rebrief`, `research`, `title`,
`retry`, `virality`, `studio`, `performance`, `credits`) refuse with a message and change nothing; run them again when
it has finished. Read-only commands (`status`, `show`, `diagnose`, `report`) always work. While such a command works,
a scheduled `run` that starts exits and is simply picked up by the next one.

When YouTube says the daily API quota is used up, uploads, Shorts and research searches wait until it resets
(about 08:00 UTC; recorded in `db/youtube_quota.json`) instead of failing; the wait is noted on the video and
never counts towards pausing it. `ideas` stops with the reset time.

A Short that fails to upload with its video is tried again on later runs while the video is still more than 30
minutes from publishing; after that, `show <id>` tells you to upload `short.mp4` yourself.

## When a step stops

| Status | Meaning | What to do |
|---|---|---|
| `SCRIPT_NEEDS_REVIEW` | The script did not pass within the limits. `script_review.md` ends with why the loop stopped. | Edit or `improve <id>`, or `approve <id>` to accept it as it is |
| `EVALUATION_FAILED` | A judge, the fact check or the audit could not finish, so nothing was scored | `improve <id>` to evaluate again. `approve <id> --accept-unevaluated` accepts it unscored |
| `CLIPS_NEEDED` | Some lines have no usable stock footage; the list is `ai_clips/NEEDED.md`. Every prompt under a `line_NNN.mp4` heading passed the relevance and renderability checks; until this video's clips have proven they pass, only a pilot batch (5) is listed. Lines whose point no clip can show are listed as explainer cards (made automatically, no Flow credits); lines under "Needs your decision" have no usable prompt | Make only the clips under `line_NNN.mp4` headings in Google Flow, save them in `ai_clips/`, `approve <id>`. Each clip is checked before it is used; a rejected one is moved to `ai_clips/rejected/` with the reason, and the next batch is listed once enough pass |
| `QA_FAILED` | A check failed; `checklist.md` and `virality.md` say which | Fix it, then `retry <id>` |
| "paused: it failed 3 times in a row" | The same stage errored on 3 runs | Fix the cause, then `retry <id>` |
| "Upload blocked" | The approval no longer matches the files, or a gate is not passed | `virality <id>` to rescore, then `approve <id>` |

## Commands

| Command | Use |
|---|---|
| `ideas` | Research outliers and propose ideas with a topic score |
| `run` | Advance every video one stage |
| `status` | List videos and their status, with what each waiting one needs from you |
| `show <id>` | The script, scores, QA report and history of one video |
| `approve <id> [--title N] [--thumb N] [--accept-unsourced] [--accept-unevaluated]` | Pass the current checkpoint. A brief with claims that have no URL or DOI needs `--accept-unsourced`; an `EVALUATION_FAILED` script needs `--accept-unevaluated` |
| `reject <id> [--note "..."]` | Drop a video |
| `improve <id> [--rounds N] [--patience N] [--force]` | More rewrite rounds on a script not yet approved (defaults: 3 rounds, patience 2). Stops at `scoring.max_total_rewrites` for the video unless `--force` |
| `rebrief <id> --story "..."` | Plan the brief again around the story concept you choose, before the brief is approved. Research is reused; the old brief is kept in `_review/brief_before_rebrief_<n>.json` |
| `research <id>` | Redo a video's web research. The script's fact check uses it from then on (`improve <id>` to re-check) |
| `title <id> "<title>"` | Lock a title; it survives every rewrite |
| `retry <id>` | Re-render a `QA_FAILED` video, or resume a paused stage |
| `virality <id>` | Rescore the finished video |
| `performance <id>` | Post-publish review from YouTube analytics |
| `studio <id> --impressions N --ctr X` | Record Studio's lifetime impressions and CTR (the API doesn't give them); see docs/ANALYTICS_FEEDBACK.md |
| `diagnose` | Funnel diagnosis of every published video from its latest analytics |
| `credits <id> [--line N --credits C --outcome ok\|failed\|rejected --note "..."]` | Record a Google Flow generation for a line (the credits Flow showed) and print the ledger: spent of the 800 budget, per line, wasted, and credits on lines since cut |
| `prompts <id> --file <path>` | Check Flow prompts you wrote yourself (or in another chat) against the script before making any clip: each is scored like a planned prompt, failing ones are repaired, lines no clip can show are marked for explainer cards. Writes `media/<id>/ai_clips/CHECKED_PROMPTS.md`; your file is only read. Headings `## Line 01` count from 1, `## line_000.mp4` from 0. Uses Claude |
| `playlists` | Add videos already on YouTube to their pillar's playlist ("How It Works", ...), creating it if missing. New uploads are added by the upload itself. Acts on the real channel |
| `calls [--video N]` | Claude calls from `llm_times.jsonl` by video and stage: count, minutes, cost, errors |
| `report` | Performance digest and rubric calibration |
| `auth-youtube` | Sign in to YouTube (opens a browser; needed again when the token is revoked) |

## Settings that control limits (`config/settings.yaml`)

The file is checked at startup; a wrong type or a value outside its range stops the program with the reason.

### Script loop (`scoring`)

| Setting | Value | Meaning |
|---|---|---|
| `script_threshold` | 70 | Minimum quality out of 100 |
| `criterion_minimums` | hook, storytelling, curiosity_retention, payoff_ending: 7 | Each of these must reach 7 whatever the total |
| `max_attempts` | 3 | Rewrite rounds in one run |
| `max_total_rewrites` | 6 | Rewrites per video across all runs |
| `improve_below` | 7 | Only criteria under this get a fix. A 7 or an 8 is accepted |
| `min_gain` | 2 | Points a rewrite must gain to be kept (unless it fixes a blocking problem without scoring lower) |
| `patience` | 1 | Rejected rewrites in a row before the loop stops |
| `regression` | 2 | A criterion falling this far is reported as a regression |
| `polish_rounds` | 0 | Keep 0: a script that passes is not rewritten |
| `judge_runs` | 2 | Independent judge runs, averaged |
| `judge_retries` | 1 | Repeats of an evaluation that errored |
| `disagreement`, `tiebreak` | 3, true | Runs this far apart on a criterion trigger one tie-break run |

### Checks on the video (`virality`, `review`, `pipeline`)

| Setting | Value | Meaning |
|---|---|---|
| `virality.min_score` | 80 | Needed on the finished video |
| `virality.pre_render_margin` | 5 | The estimate before the render may be this far under and still render |
| `virality.auto_revise_rounds` | 0 | Keep 0: an approved script is never rewritten automatically |
| `virality.judge_runs` | 3 | Independent checklist runs, decided by majority; a tie counts as fail, and on a critical item goes to you |
| `review.max_rounds` | 4 | Footage rounds: review, swap rejects, review what changed |
| `review.max_fallback_share`, `max_card_share`, `min_varied_pace`, `max_slow_share`, `pause_seconds`, `pauses_per_minute`, `min_audible_pauses` | 0.05, 0.02, 0.15, 0.35, 0.8, 0.5, 0.8 | Quality checklist P3, P8, N2 and N3 thresholds (docs/QUALITY_CHECKLIST.md) |
| `analytics.min_views`, `min_impressions`, `ctr_floor`, `min_hours` | 100, 1000, 4.0, 48 | Below these the funnel diagnosis refuses to conclude (docs/ANALYTICS_FEEDBACK.md); `min_views` also gates the lessons log |
| `analytics.lessons_entries`, `lessons_chars` | 10, 2000 | Whole lessons entries the writer and brief see, newest first |
| `render.max_shot_seconds` | 5.0 | A cut at least this often |
| `render.intro_fade` | 0.3 | Seconds the channel intro dips in from and out to black (0 = hard cuts) |
| `render.cta` | on, 0.35, 5 s | The silent Like / Comment / Subscribe badge in the lower right: once at this share of the running time (at a line start) for this long, and over the spoken outro. `mid_share: 0` keeps only the outro one; `enabled: false` turns it off. Its two titles are editable |
| `llm.cli_timeout_minutes` | 15 | A Claude Code call still running after this is an error |
| `upload.publish_weekday`, `min_days_between` | saturday, 6 | One video a week in a steady slot (at `publish_hour_utc`); `""` = the next free day |
| `upload.short_delay_days` | 3 | The Short goes out this many days after its video, between main videos (0 = together) |
| `upload.playlists` | true | Each upload joins its pillar's playlist, created (public) if missing |
| `visuals.min_renderable`, `min_point_visible` | 6, 4 | Gate 1: a prompt a video model can't render goes back for repair; a line with nothing to film becomes an explainer card |
| `visuals.min_clip_relevance` | 70 | The clip check's pass mark for a finished Flow clip (the prompt check uses `min_relevance`, 75) |
| `visuals.min_visibility` | 7 | Prompt check: a prompt whose subject won't be clearly lit (0-10) is repaired |
| `visuals.min_clip_brightness` | 25 | Clip check: a finished clip darker than this (mean frame brightness 0-255) is rejected |
| `visuals.render_risks` | 6 sentences | What Flow got wrong before; the planner avoids them and the prompt check scores a prompt asking for one as hard to render. Edit freely |
| `visuals.flow_pilot`, `pilot_pass_share` | 5, 0.5 | Flow clips listed at once until, of the last 2 × this many checks, at least this many were made and this share passed |
| `pipeline.max_stage_failures` | 3 | Failures in a row before a stage is paused |

### Speed (`llm`, `render`)

| Setting | Value | Meaning |
|---|---|---|
| `llm.parallel` | 3 | Independent Claude calls at once. Lower it if you hit usage limits |
| `render.workers` | 3 | Shots rendered at once |

## The channel's writing style

`config/style_guide.md` is the one place the writing style lives. The writer, every rewrite and every judge read it,
so editing it changes how scripts are written and judged. The habits it bans are also checked in code; their limits
are in `scoring.rules` (`banned_phrases`, `max_question_share`, `max_same_opening`, `max_attributions`, ...).

## Files worth knowing in `media/<id>/`

| File | What it is |
|---|---|
| `research.md` | Web sources, each quote marked found or not found on its page, findings, and what couldn't be found |
| `brief.md` | Claims, sources, story concepts, hooks, outline |
| `script_review.md` | Scores, every version tried, and why the rewrite loop stopped |
| `_review/revision_plan_<n>.json` | The consolidated plan sent to the writer in rewrite n |
| `thumb_1.jpg` ... `thumb_3.jpg` | The thumbnail variants: upload them to YouTube Studio's Test & compare after the upload |
| `ai_clips/NEEDED.md`, `ai_clips/prompts.json` | Flow clips to make, and what each existing clip was made to show |
| `ai_clips/CHECKED_PROMPTS.md` | Your own prompt file after `prompts <id> --file`: which prompts are ready, repaired, cards or held |
| `_review/clips_passed_for.json` | The narration each passed clip was checked against; a reworded line's clip is checked again |
| `checklist.md`, `virality.md` | The quality checklist and the pre-publish evaluation with all gates |
| `_review/render.json` | Whether the last render finished and which script it was made from |
| `title_plan.md`, `thumbnail_plan.md` | Scored title and thumbnail candidates with image prompts |

`llm_times.jsonl` in the project root has one line per Claude call: which evaluation, seconds, tokens, cost when the
provider reports it, and the error if it failed.

## Cutting or adding lines in an approved script

Safe. Flow clips, explainer cards and passed footage follow their lines automatically: the next `run` renumbers them
before anything else, moves the clips of cut lines to `ai_clips/unused/`, and notes what moved in the video's history
(`show <id>`). Edit lines in place rather than retyping them, so each keeps its id.

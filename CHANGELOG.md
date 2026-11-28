# Changelog

## 2026-11-28: reach: a weekly slot, Shorts between videos, playlists, a comment to pin, a stricter opening check

From the channel's numbers (2.6% click rate, half the viewers gone by 90 s, five videos at uneven intervals, search
1-14 views a video), what the pipeline can do itself:

- **A steady weekly slot.** `upload.next_publish_time` picks `upload.publish_weekday` (saturday) at `publish_hour_utc`
  (15:00 UTC, 20:30 IST), at least `upload.min_days_between` (6) days after the latest scheduled or published video.
  Before: the next day.
- **Shorts between main videos.** A Short is scheduled `upload.short_delay_days` (3) after its video
  (`upload.short_publish_time`); a failed Short is retried until its own slot (`pipeline.short_state(delay_days=)`).
  The Shorts planner now requires a first line that hooks on its own in the first second.
- **Playlists by pillar.** The upload adds each video to its pillar's playlist ("How It Works", "Science
  Breakthroughs", "Space & Earth", "AI & Future"), created public if the channel has none with that title, remembered in
  `youtube_playlists.json` beside the database; a fourth resumable upload step (`metadata.upload.playlist`).
  `upload.playlists` turns it off. New command `playlists` adds videos already on YouTube.
- **A comment to pin.** The metadata step writes `pinned_comment`: a short line ending in one specific question
  viewers can argue about (#10's lessons). The API can't pin comments, so the final checkpoint's message gives it to
  you with the thumbnail variants for Studio's Test & compare and the end-screen reminder.
- **A stricter opening check.** `docs/VIRALITY_CHECKLIST.md` gains **C8**: the opening starts on the conflict or
  surprise, not background or what is missing, and no early question hangs without an answer (#10's 7-day lessons:
  the steepest drops were on exactly those lines). Section C now has 8 items; the checklist version changes.

Not automatable through the API, so left to you in YouTube Studio: Test & compare, end screens, pinning, Studio's
impressions and CTR (`studio <id>`), replying to comments, sharing in communities. Tests: 6 added; 3 updated
(checklist item count and section C points; two Short tests now set `short_delay_days: 0`). Undo: the four
`upload.*` settings (`publish_weekday: ""`, `min_days_between: 0`, `short_delay_days: 0`, `playlists: false`) and
remove C8.

## 2026-11-28: the intro blends in, and a call to action is added

**The intro** (added to every video after the Spark since before this date, now the creator's own Flow animation)
used to start and stop on hard cuts, with its sound starting at full level. It now dips in from and out to black over
`render.intro_fade` (0.3 s), and its sound fades in over 0.1 s and out over 0.4 s (`intro.audio`). The narration
waits for it as before, so it never talks over it.

**A call to action** (new `stages/cta.py`): a silent badge in the channel's label style (dark glass, yellow edge,
Like and Comment chips and a yellow Subscribe button) slides into the lower right twice: for 5 s at the first line
start after 35% of the running time ("Enjoying the evidence?"), and over the spoken outro, which already asks viewers
to subscribe ("Tell us what you think"). It has no sound and adds no time, so the narration and pacing are unchanged;
the lower left stays free for the on-screen labels. It is drawn on the finished shot clips before they are joined,
keeping each clip's codec and frame count, so the join still copies without re-encoding. Windows are recorded in
`_review/cta.json`. Settings: `render.cta` (`enabled`, `mid_share`, `seconds`, `mid_title`, `outro_title`) and
`render.intro_fade`, validated at startup (`config.cta_problems`). Undo: `render.cta.enabled: false` and
`render.intro_fade: 0`. Tests: 3 added (`test_the_call_to_action_*`, `test_call_to_action_and_intro_fade_settings_are_checked`);
`test_stock_clips_render_with_cards` covers shots without line numbers (no badge).

## 2026-11-28: the creator's own channel intro, 4.5 s, matching the logo

`assets/intro.mp4` is now a 4.5-second intro built from the creator's Google Flow clip of the logo animation: a
golden four-pointed sparkle appears and a white rounded checkmark draws itself up to it, with two small sparkles, on
a navy starfield (the profile picture's mark). Once it settles (2.6 s), "Spark and Proof" and "Science, explained with
evidence." slide in to its right in the banner's fonts and colours. Its sound is the clip's own, levelled to the
narration (about -23 LUFS; #12's narration measures -22.6). It still plays right after the Spark; the intro slot
follows the file's length, so videos are about half a second longer than with the old 4-second card.

Built by the new `branding/make_intro.py "<flow clip>"` (rerun it on any future Flow clip; `--settle`, `--length`):
it trims the clip, places the text from the measured position of the drawing, levels the sound, moves an existing
intro aside (never deleted) and saves the Flow source at render size as `assets/intro_flow.mp4`, whose presence makes
the source record list the intro as a Flow clip (`provider: google_flow`). Swapping in the exact logo was tried and
dropped: the Flow checkmark is narrower, and every swap (dissolve, flare) showed both. The intro shot's origin stays
`graphic` (an animated symbol, not realistic footage); uploads are already marked as containing synthetic media.

Kept: the creator's first, 8-second Flow intro (network lines resolving into an emblem; no name, and longer than the
3-5 s that suits an intro) as `assets/intro_flow_8s_2026-11-28.mp4`, and the old generated card as
`assets/intro_generated_2026-11-07.mp4`. Undo: move either back to `assets/intro.mp4`. No pipeline code changed for
the intro itself.

## 2026-11-28: videos aim for 9 minutes (7-12), not 14 (10-18)

Viewers watched about 4 minutes of every video whatever its length: #1 (15:08) 4:06, #4 (12:49) 4:18, #10 (13:07)
4:12. The extra minutes added little watch time and lowered the share watched (27-34%). `niche.yaml` `format`:
`target_minutes` 14 to 9, `min_minutes` 10 to 7, `max_minutes` 18 to 12. The writer's word targets follow
(1,015-1,740 words, aim 1,305 at 145 wpm) and the QA length check (P1) allows 7-12 minutes plus intro and outro.
Scripts already written are not changed. Undo: set the three values back. `test_hook_matches_the_narration_pace`
updated; QUALITY_CHECKLIST P1, 08_CONFIGURATION_GUIDE and 10_AI_PROJECT_CONTEXT updated.

## 2026-11-28: a daily scheduled run

No `run` happened between 15 and 28 November (#12 was made with steps run by hand), so the analytics snapshots for
#6 (7 days), #10 (all four) and #12 were never saved, and the writer learned nothing from them. A Windows scheduled
task `ytauto-daily` now runs `daily_run.bat` (new, repo root) at 11:00 IST every day, or as soon as the PC is back on
after a missed time; output goes to `db\run_log.txt`. No code changed; checkpoints still wait for `approve`. Undo:
`Unregister-ScheduledTask -TaskName ytauto-daily`. README's scheduling section is updated (it described a 30-minute
task for the old `D:\Youtube` checkout).

Also found: a `run` started from inside a Claude desktop session inherits that session's Claude settings and can
fail to sign in ("OAuth session expired"); the scheduled task and an ordinary terminal use the Claude Code CLI's own
sign-in.

## 2026-11-28: Flow prompts ask for a clearly lit subject, and dark clips are caught

Some Flow clips were too dark to see. Measured on video #12's 72 clips, the median brightness was 61/255 (well-exposed
video is usually around 100-130). The four darkest, under 25, were near-silhouettes with the submarine barely
visible, and the clip check accepted them. The channel style asked for "deep navy blue" and a "darker" lower-left,
and the render-risk list told the planner to say there was no light from above.

- **`script.FLOW_STYLE` asks for bright, balanced lighting:** a clearly lit, fully visible subject, correct exposure,
  realistic colours, open shadows and sharp focus. Navy and yellow appear only as accents. The lower-left stays
  uncluttered for the on-screen label, which has its own dark glass, but no longer darker.
- **Scene cards have a `lighting` field** (where the light comes from and how it falls on the subject). It goes into
  the prompt after the required elements. A dark place (deep sea, night, a dim room) is planned with the subject lit
  by its own lamps, a work light or a soft fill, and the darkness kept in the background, never a silhouette. Cards
  planned before today have no lighting line, so their prompts carry only the style's.
- **The planner also gives** the camera angle and where the subject sits in the frame, background details for the
  setting, and the same look, setting and colours for a subject across neighbouring lines.
- **The prompt check (Gate 1) scores `visibility` 0-10.** Under `visuals.min_visibility` (7), the prompt is repaired,
  and the repair is told to light the subject. Prompts reused from earlier runs have no visibility score, so they
  keep their earlier verdict.
- **The clip check (Gate 2) measures brightness:** the mean of the frames taken across the clip. A clip under
  `visuals.min_clip_brightness` (25) is rejected as too dark, whatever the reviewer says. The value is logged with
  each clip check.
- The render-risk line about dark water now says to name the light on the subject.
- 3 tests added, 7 updated (the prompt check's new score).

Script accuracy still comes first. The prompt check rejects on relevance, subject match and accuracy exactly as
before; lighting is an extra condition, never a reason to change what a shot shows.

| Default | Was | Now |
|---|---|---|
| Flow style lighting | "deep navy blue", lower-left "darker" | bright, balanced, subject clearly lit |
| `visuals.min_visibility` | none | 7 |
| `visuals.min_clip_brightness` | none | 25 |

## 2026-11-28: a passed clip is checked again when its line is reworded (AUD-45)

Video #12's fact fixes reworded 25 lines after their Flow clips had passed the clip check. The check remembered a
clip by its file alone, so none of them was checked against the new wording.

- **`check_new_clips` records the narration each clip passed for** (`_review/clips_passed_for.json`, keyed by the
  clip's content). When that line's narration has changed, the clip is checked again before it is used.
  - A clip that still fits stays, and its record takes the new wording.
  - A clip that no longer fits is moved to `ai_clips/rejected/` like any rejected clip, and its line asks for a new
    clip, with the reason starting "the line was reworded after this clip passed". Its Flow credits are not marked as
    wasted, because it fitted the line it was made for.
  - Each re-check is logged as `clip_recheck` in `_review/visual_log.jsonl`, with the old and new wording.
- A clip moved to another line number by `realign` keeps its record: the comparison is by wording, not by number.
- Clips that passed before this record existed take today's wording as their baseline and are not checked again now.
  So video #12's past rewording is not caught retroactively; only changes from here on are.
- 2 tests added.

## 2026-11-28: scores that don't fall, and Flow prompts checked before any clip is made

Two problems from the live channel. Script scores fell after rewrites. And Flow clips didn't match their lines, which
cost regenerations and credits.

**Why scores fell (`script_versions` of videos #2, #6 and #10):**
- The judge is noisy. The same text scored 73.2 then 70.0 (#10), 60.0 then 59.5 (#2), and 66.8 then 70.5 (#6). Each
  new run of the loop judged its starting script again, and the new number replaced the stored score.
- `compare` kept a rewrite that fixed a blocking problem even when it scored up to 2 points lower (`min_gain`).
- The post-render virality revision replaced the script when it fell by less than 2 points (`scoring.regression`).

**Why clips didn't match (`media/00012/_review/visual_log.jsonl`: 72 clip checks, 37 rejections):**
- Video #12's 66 prompts were written outside the pipeline, so none went through the prompt check (Gate 1).
- Most rejections were the video model drawing a reasonable prompt wrong, not a mismatched prompt. It produced
  garbled text on maps, dials and boards (7), the wrong counts or physics (cube, spirit level, light loop, fringes),
  malformed instruments, bubble plumes and lit windows on "silent" submarines, and subjects that morph.
- 10 clips were rejected only for relevance 70-74 against the bar of 75, with nothing else wrong. You kept all of them
  by hand afterwards.
- Only a few prompts were about the wrong thing, such as hands on a chart for "this machine", or a laptop for "navies
  don't publish their methods".

**Changed:**
- **The kept score never falls.** `compare` keeps a rewrite that fixes a blocking problem only if it scores the same
  or higher; otherwise the higher-scoring version stays, and the reason says so. The virality revision is used only
  if it doesn't score lower.
- **An unchanged script keeps its score** (`scorer.earlier_judgement`). Each version now stores its fingerprint and
  `judge_key` (rubric, style guide, channel text, model, effort, judge runs). The same script under the same judge
  reuses its judgement, with no Claude call. A changed rubric or style guide means a fresh judgement. Versions stored
  before today have no key, so they are judged once more.
- **`python -m ytauto prompts <id> --file <path>`** checks hand-written prompts before any clip is made. Every prompt
  gets the same review and rules as a planned one (`visual_plan.prompt_problems`). A failing prompt is repaired from a
  scene card that is told why it failed, and a line no clip can show is marked for an explainer card.
  - It writes `ai_clips/CHECKED_PROMPTS.md` and records passed and repaired prompts for the clip check, replacing a
    stale scene card. Your file is only read.
  - It reads your format (`### Line 01`, counted from 1) and NEEDED.md's (`## line_000.mp4`). On your v4 file it finds
    66 prompts and skips the 4 explainer-card notes.
- **`visuals.render_risks`** lists six failure patterns from video #12's clip checks. The planner plans around them,
  and the prompt check scores a prompt that asks for one as hard to render. You can edit the list.
- **`visuals.min_clip_relevance` (70)** is the clip check's own pass mark. The prompt check keeps `min_relevance` (75).
- **The stock-trope rule ignores negations.** "no holograms or on-screen interfaces" no longer counts as a hologram.
  Before this fix, every one of video #12's prompts would have been flagged.
- 10 tests added.

**Not changed:**
- Judges are still noisy for scripts that do change. Under the stricter rule, a rewrite that fixes a fact but scores a
  point lower from noise is not kept, and the fix waits for a later round or for you.
- A clip that already passed is not re-checked when its line's narration changes later (as #12's fact fixes did to
  25 lines). Fixed the same day (AUD-45, entry above).

| Default | Was | Now |
|---|---|---|
| A rewrite that fixes a blocking problem | kept up to `min_gain` (2) points lower | kept only at the same or a higher score |
| Virality revision | used unless 2+ points lower | used only if not lower |
| `visuals.min_clip_relevance` | (used `min_relevance`, 75) | 70 |
| `visuals.render_risks` | none | 6 patterns |

## 2026-11-25: respellings are spoken as syllables, not letters

Kokoro reads a short run of capitals as letters, and respellings mark the stressed syllable in capitals. So
"doh-dek-uh-HEE-drun" was said "doh-dek-uh-aitch-ee-ee-drun" (video #10, published, several names) and "NAW-tih-lus"
began "en-ay-double-u" (video #12, found before upload).

- **`script.spoken` gives the voice hyphenated respellings in lower case** (`script._sayable`). Letters that stand alone
  ("L L M") and one-word abbreviations ("GPS") are unchanged. The stored guides, captions and `voice_hash` don't change,
  so finished narration is not re-recorded; it needs a new recording to lose the fault.
- The speech check's tolerance for misheard names (2026-11-14, AUD-40) can hide this kind of fault, because the
  recogniser's spelling of a badly said name looks like a near miss. It is unchanged.
- 1 test added, 1 updated.

## 2026-11-15: relevance bar 75; a reused prompt is judged against today's bar

Video #2 held 30 lines with no usable prompt, most at relevance 74-84 against a bar of 85.

- **`visuals.min_relevance` is 75** (it applies to the prompt check and to the clip check).
- **A reused prompt is judged again against the current minimums** (`visual_plan.score_problems`, used by `decide`
  and `earlier_outcomes`). Since prompts are planned once (2026-11-14), a reused prompt had kept the verdict of the
  run that planned it, so changing a minimum did nothing to lines already planned. The stored review scores are
  re-read with no Claude call; problems that aren't scores (misleading or unrelated elements, stock tropes) stay.
- Effect on video #2: 11 of the 30 held lines now have a ready prompt; 19 stay held.
- 1 test added.

| Default | Was | Now |
|---|---|---|
| `visuals.min_relevance` | 85 | 75 |

## 2026-11-14: approved work stays approved (no more run-after-run churn)

Video #10 took three days because each run re-decided work already settled. Four causes, all fixed:

- **A line keeps the stock clip the review passed for it** (`assets._approved_footage`, from `_review/footage_ok.json`).
  The picker prefers unused clips, so any change to an earlier line shifted later lines' picks to new clips that
  were reviewed afresh.
- **Every footage call on approved footage is settled**, not only off-topic (`review.settle`: people, cut-out,
  illustration...): the review passed the same picture before. Text and label problems are still reported.
- **The after-render review goes through `settle` too** (below).
- **A line's last Flow-prompt outcome is reused** (`visual_plan.earlier_outcomes`): a ready prompt stays the same
  prompt and a held line stays held, with no Claude calls, until a clip made from it is rejected or its narration
  changes. Prompt rows in `visual_log.jsonl` now record the narration.
- **The speech check reads a recogniser's near-misses of expected words as heard** (`evidence._as_heard`):
  names and compounds ("kor tussem" for Kortessem, "useware" for use-wear, "nowhere" for "no wear"). Video #10
  failed its technical gate on 22 captions and one "missing" line, all spoken correctly; now 7 of 494 (under 3%).
  Only words of the expected text can match, so speech that isn't there still isn't heard.
- Video #10: line 78's label changed to "Built from texts, not digs" (the review read the old one as garbled).
- Video #10: line 32's visual note set back to the one its approved clip was found for (DB backup in `backups/`).
- 3 tests added, 2 updated.

### The render review no longer throws out footage already passed

- **`review.final_frames` findings go through `review.settle`**, like the shot review's. Before, the after-render
  review re-judged stock already passed for its line, called one or two clips off-topic on each render and added them
  to `review_exclude.json`. Each was its line's only approved clip, so the line fell back to section filler, which
  failed, and the run stopped for a Flow clip: video #10 lost lines 46, then 22 and 77, then 32. Concrete faults
  (people, text, cut-outs) still exclude a clip.
- Video #10: clip 116192 (line 32) taken off `review_exclude.json` (backup in `_review/`).
- 1 test.

## 2026-11-14: Flow checks recalibrated after video #10's first re-plan

The first re-plan under the new checks turned 34 of 35 lines into explainer cards, line 0 included.

- **`min_point_visible` 7 → 4**, and the reviewer now scores 0-3 only for a line with nothing to film (pure argument,
  a quotation, a statement about records); a filmable line with the narration carrying its point stays a Flow clip.
- **`min_renderable` 7 → 6**: the second re-plan held 13 lines that scored 6, five of them at relevance 85-90.
- **The planner uses `method: graphic` only** for numbers, size or count comparisons, maps, timelines or quotations.
- **`SceneCard.shows_main_subject`** decides when the main subject's description is added. Before, a name match
  ("Roman") put the dodecahedron's description on line 63's roof tiles and teeth.
- **The pilot judges the last `2 × flow_pilot` clip checks**, not all of them, so a video with an old run of
  rejects (video #10: 6 of 60) can leave the pilot once new clips pass.
- The 34 cards from the first re-plan were set aside (`_review/graphics_before_replan_2026-11-14.json`).
- 1 test added, 3 updated.

| Default | Was | Now |
|---|---|---|
| `visuals.min_point_visible` | 7 | 4 |
| `visuals.min_renderable` | 7 | 6 (13 of video #10's held lines scored 6) |

## 2026-11-14: Flow clips that fit their lines (video #10: 51 of 54 rejected)

Root causes and evidence: docs/VISUALS.md, section "2026-11-14".

- **Gate 2 rejects a clip only for real problems** (`blocking_problems`: a different subject, a contradiction, a false
  impression) or low scores; the reviewer's notes are kept but never reject a usable clip alone (10 did).
- **Gate 1 checks a prompt can be rendered** (`renderable`) and that a clip would show the line's point
  (`point_visible`); lines whose point needs a diagram become explainer cards (`graphics.add`), not Flow clips.
- **The scene plan's `method` is read**: diagram lines never reach Flow.
- **A rare subject is described physically in every prompt** (`VideoContext.appearance`).
- **A pilot batch first**: 5 clips until half of the checked clips pass, then the rest. `NEEDED.md` shows credits used.
- New settings `visuals.min_renderable`, `min_point_visible` (7), `flow_pilot` (5), `pilot_pass_share` (0.5).
- 8 tests.

## 2026-11-14: Google Flow credit ledger

- **`media/<id>/_review/flow_credits.json`** records every Flow generation with the credits Flow charged and its
  outcome (ok, failed, rejected), against a budget of 800 per video (`stages/flow_credits.py`).
- **`python -m ytauto credits <id>`** prints the ledger; with `--line N --credits C` it records a generation.
- **Gate 2 marks a rejected clip's credits** as spent on a reject.
- **The ledger follows its lines** when the script changes: `realign.run` renumbers it with the clips; a cut line's
  credits stay spent and are reported as "lines since cut". Before this, entries kept their old line numbers.
- 3 tests.

## 2026-11-13: project audit (docs/project-audit/)

- **Analytics snapshots collected late are measured at their own age.** Before, if `run` didn't run for a while,
  every overdue snapshot (6h, 24h, 48h...) was saved with today's totals and live counts. Now the Analytics window
  ends at the snapshot's age, live counts are used only on time, and each snapshot records `collected_late` and
  `window_end`. `report` no longer crashes on a snapshot YouTube hadn't processed.
- **Studio CTR reaches the writer and the title planner** (it was used only by `diagnose` and `performance.md`).
- **A failed title or thumbnail plan is tried again** instead of being served from cache for that script for ever.
- **Telegram can't stop the pipeline.** A failed poll or message is logged and every stage still runs; presses are
  saved one by one, so none is lost or applied twice.
- **ffmpeg/ffprobe calls stop after 2 hours** (`media_tools.TIMEOUT_S`) instead of holding `db/run.lock` for ever.
- **Gate 2 never judges a rejected clip's old frames** when a remade clip can't be decoded.
- **A new video and its "created" event are one transaction.**
- **Unknown ids** in `retry`, `show`, `reject`, `performance` give a message instead of a traceback.
- `requirements.txt` declares `numpy` and `onnxruntime` (imported directly; already installed).
- `.env.example` no longer holds a key value. **Rotate the Vultr key that was in it.**
- 19 regression tests in `tests/test_audit_2026_11_13.py`; full suite 281 passed.

No database table, column or row changed; no setting changed.

### Phase 1 of the fix plan (docs/project-audit/ACTION_PLAN.md)

- **Commands that change a video refuse while `run` works** (they take `db/run.lock`), so two writers can no longer
  overwrite each other's data in the same row. Read-only commands are unaffected.
- **A Short that failed to upload is tried again** on later runs while its video is still scheduled; too close to
  publishing, you get one note to upload `short.mp4` yourself.
- **The 3D-motion (parallax) render has a time limit** like every other ffmpeg call.
- **The Telegram offset file lives beside the database** (`approvals.offset_file`); same `db/` folder in production.
- **The lessons log path can be redirected** with `YTAUTO_LESSONS`; tests use a temporary file, never `docs/LESSONS.md`.
- 7 more regression tests; full suite 288 passed.

### Phase 2 of the fix plan: tests before refactors

- 20 tests in `tests/test_coverage_2026_11_13.py` for paths that had none: every Claude Code CLI and API failure
  answer, the malformed-answer retry and the network-outage wait, YouTube token refresh and revocation, and
  failures during render, narration and research. All pass on the existing code; no behaviour changed.
  Full suite 308 passed.

### Phase 3 of the fix plan: external limits

- **A used-up YouTube quota waits instead of failing** (`ytauto/quota.py`). YouTube's quota error is recorded in
  `db/youtube_quota.json` until about 08:00 UTC; research calls stop without spending; uploads and Shorts wait and
  never count towards pausing a video; hashtags and the title plan's competition check skip without caching the gap;
  `ideas` says so instead of a traceback.
- **Research only fetches public web pages**: http(s) to public internet addresses; each redirect is checked
  before it is followed (at most 5).
- **The Claude system prompt goes through a file** (`--system-prompt-file`), so long prompts can't hit Windows'
  32,767-character command-line limit. Confirmed with one live call (a 15,000-character system prompt was followed).
- 15 more tests; full suite 323 passed.

### Phase 4 of the fix plan: `PUBLISHED`

- **New status `PUBLISHED`** after `SCHEDULED`: the next `run` checks once per run (1 quota unit) whether YouTube shows a
  scheduled video public, and moves it on. The three videos already public move on the first live run.
- **A video still private after its publish time isn't measured**: its snapshots wait until it is out.
- `made public early/late` is noted only when YouTube's time is more than 5 minutes off the schedule.
- Analytics, `report`, `diagnose`, lessons and the Short retry read both statuses (`db.UPLOADED`); the pillar mix
  still counts every uploaded video, as `niche.yaml` says.
- 6 more tests; full suite 329 passed. No schema change (status is a text column).

### Phase 5 of the fix plan: measure cost first

- **Every Claude call in `llm_times.jsonl` now says which video and stage it was for** (`llm.labels`, carried into
  parallel calls). Older lines show `-`.
- **`python -m ytauto calls [--video N]`** sums the log by video, stage and call: count, minutes, cost, errors.
- Measured before changing anything: no repeated work worth cutting in the 232 logged calls (details in the action plan).
- `YTAUTO_LLM_LOG` points the log elsewhere.
- Two lines a test script of this audit had written to the real log were removed (backup kept outside the project).
- 4 more tests; full suite 333 passed.

### Phase 6 of the fix plan: structure

- **`pipeline.produce` is split into steps** (`_prepare`, `_package`, `_judge`, `_revise_or_fail`, `_save_review`) sharing
  one `_Production`; `produce` keeps the footage rounds (≈250 → 99 lines). No behaviour change apart from the next item.
- **Fixed while splitting:** title strategies are recorded for every video, not only when you lock a title, so
  results by strategy reach analytics and the title planner (#1 and #4 had none).
- **One retry policy** for every evaluation (`scorer.attempt` with an optional retry count); `scorer.numbered` is public.
- **Thresholds moved to `settings.yaml`** with today's values and validated ranges: `review` (checklist P3, P8, N2,
  N3), new `analytics` section (diagnosis floors), `render.max_shot_seconds`, `llm.cli_timeout_minutes`.
- **Dead code removed**: `Status.RENDERED`, `require_ffmpeg`, `script.flow_requests`, `script._target_words` and
  unused constants and imports.
- 5 more tests; full suite 338 passed. No database change.

### Phase 7 of the fix plan: your decisions

- **Lessons reach the writer whole, recent and from enough viewers.** The brief and script prompts get whole
  `docs/LESSONS.md` entries, newest first (`analytics.lessons_entries` 10, `analytics.lessons_chars` 2,000; the newest
  qualifying entry always whole), only from videos with at least `analytics.min_views` (100) views. No lessons are
  written below that floor. Before, the last 2,000 characters went in, cut mid-sentence (half of #4's entry).
- **graphify hooks removed** from `.claude/settings.json` (graphify isn't installed; the file is back to its
  pre-graphify content).
- 3 more tests; full suite 341 passed.

## 2026-11-12

- **10-minute videos are allowed**: `niche.yaml` `format.min_minutes` 12 to 10. The quality audit asks for flat
  stretches to be cut, and the 12-minute floor rejected the result (video #4's rewrite came in at 11.2 minutes). The
  14-minute target is unchanged.
- **`rebrief <id> --story "..."`** plans a brief again around a chosen story concept, before the brief is approved.
  The research is reused and the earlier brief is kept in `_review/brief_before_rebrief_<n>.json`.
- **Fixed:** `analytics.collect` used a variable before it was set; an end-to-end collect test now covers it.
- **Docs:** CLAUDE.md rewritten as the Claude Code entry point (doc map, conventions, testing, database and security
  rules); README, ARCHITECTURE, WORKFLOW, QUALITY_CHECKLIST and SKILLS_GUIDE corrected to match the code (statuses,
  analytics snapshot times, CLI commands, voice and footage defaults, checklist thresholds).

## 2026-11-11: architecture audit

A backup of the code, config and database from before these changes is in `backups/`.

### Script improvement loop

- **Rewrites are limited per video, not only per run.** New `scoring.max_total_rewrites` (6). Re-running `improve`
  can no longer rewrite a script without end; `--force` lifts the limit for one run.
- **Only what is below the bar is rewritten.** `scoring.improve_below` 9 to 7: a criterion at 7 or 8 no longer gets a fix.
- **Four criteria must each reach 7**: hook, storytelling, curiosity and retention, payoff (`scoring.criterion_minimums`).
  Before, only the total counted.
- **A rewrite that pushes one of those four under its minimum is rejected**, even if the total rose.
- **One consolidated plan per round**, saved as `_review/revision_plan_<n>.json`, with blocking issues first and each
  issue tracked as resolved, unresolved, new or reopened.
- **The loop says why it stopped.** `script_review.md` ends with a "Rewrite loop" section; the score card has a `loop` entry.
- **A writer failure keeps the best version** and hands it to you; before, the draft was lost and the run started over.
- **An approved script is never rewritten automatically.** `virality.auto_revise_rounds` 1 to 0. If you turn it on,
  the revision is labelled, counted against the per-video limit, and rejected if quality falls.

### Publishing and uploads

- **An upload that fails partway resumes; it never uploads the video twice.** Each step (video, thumbnail, captions)
  is saved as it succeeds.
- **A render must be finished and made from the current script** to be approved or uploaded (`_review/render.json`).
- **A Short is checked before it can be uploaded**: its picture and sound must both be the planned length. A Short
  that fails is dropped and the video goes on without it.
- **The Short's picture now stops at the cut length.** With ffmpeg 9 it ran to the end of the source video.
- **Sign-in starts a fresh login when the saved token is revoked**; it crashed before.

### Research brief

- **A brief whose claims have no URL or DOI can't be approved by accident.** `approve <id>` refuses and lists the
  claims; `approve <id> --accept-unsourced` accepts them and records that you did.
- **The project is a git repository.** Secrets, the database, media, models and backups are ignored.

### Growth audit (see docs/GROWTH_AUDIT.md)

- **Diagnosis from real analytics**: retention is in the bottom 10% of similar-length videos by the midpoint on both
  videos with data; search brings 2-4% of views; impressions and CTR are not available from the API.
- **The roadmap line is gone**: the story framework no longer asks for "what the viewer will understand by the end",
  and such lines are a blocking banned phrase. Both published examples sit in measured drops.
- **Topic demand**: Shorts no longer count as demand for a documentary; each signal has age and views per day; an
  idea backed by fewer than 2 channels is not recommended.
- **Analytics**: missing numbers are stored as unknown, not zero; traffic sources and relative retention are collected;
  `diagnose` names the funnel stage with sample-size limits; `studio` records Studio's impressions and CTR; real
  publish times are read from YouTube.
- **Packaging confirmed from Studio** (2.7% and 2.6% CTR on 1.5K and 1.1K impressions): thumbnails are no longer
  dimmed to 55%; a shade goes behind the text only where the picture is bright. The diagnosis names packaging when CTR
  is under 4% on 1,000+ impressions.
- Guides: docs/GROWTH_AUDIT.md, ANALYTICS_FEEDBACK.md, TOPIC_RESEARCH_GUIDE.md, TITLE_THUMBNAIL_GUIDE.md.

### Script-aware visuals (see docs/VISUALS.md)

- **Flow prompts are planned from the whole script**: a video context, then a scene card per line (subject, action,
  literal / explanatory / metaphorical, required and forbidden elements) written with the lines either side.
- **The prompt is assembled in code, subject first, style last.**
- **Gate 1**: every prompt is reviewed before it reaches `NEEDED.md`; code applies the thresholds, refuses metaphors
  the narration doesn't use and stock tropes the script never mentions, and repairs at most twice.
- **Gate 2**: every clip you save is checked from six frames across its length against its scene before it is used;
  a rejected clip goes to `ai_clips/rejected/` and the line asks again with the reason.
- **Stock notes no longer drift to mood shots**, and the footage reviewer no longer passes any "clear metaphor".
- New `visuals` settings; every card, prompt and check is logged to `_review/visual_log.jsonl`.

### Writing upgrade (see docs/WRITING_UPGRADE.md)

- **`config/style_guide.md`**: one style guide, read by the writer, every rewrite and every judge.
- **Writing habits checked in code**: stock AI phrases (blocking), formula transitions, runs of identical sentence
  openings, too many questions, the same visual note everywhere, stacked attributions.
- **The writer gets the checked web research and the last six videos' openings.**
- **Pronunciations**: hard names are respelled for the narrator only; captions keep the real spelling.
- **The judge** uses the channel's scoring anchors and judges against the style guide, not its own taste.

### Stable line ids

- **Every script line has a permanent id** that survives rewrites (matched by narration) and is never set by the model.
- **Per-line files are renumbered automatically when lines are cut, added or moved**: Flow clips, their prompts,
  explainer cards and passed footage, all at once, at the start of the next run. Clips of cut lines go to
  `ai_clips/unused/`. This is the fault that put 15 cards under the wrong narration on video #3.

### Research stage

- **Every video is researched on the web before its brief** (`stages/research.py`). One Claude call with web search
  and page reading collects sources with short verbatim quotes; code then fetches each page and checks the quotes are
  really there. Saved as `research.md`; the brief cites its links and the fact check checks against it.
- **`research <id>`** redoes the research for a video already past the brief (then `improve <id>` re-checks the script).
- Web tools are given to that one call only; every other Claude call still runs with no tools.

### Second pass (remaining modules)

- **Three virality judge runs, decided by majority** (`virality.judge_runs` 2 to 3). A critical item goes to you only
  on a tie, so one dissenting judge no longer blocks a video the other two passed. The runs happen at the same time.
- **Idea research stops when `YOUTUBE_API_KEY` is missing** in a live run, instead of using built-in sample videos.
- **Channels with a hidden subscriber count are skipped** when looking for outliers.
- **An arXiv copy of a paper published at a named venue (NeurIPS, a journal...) is not a preprint.**
- **Research links attach only to the publication actually named.**
- **A video you make public early is measured from when it went out.**

### Statuses

- **`NEEDS_HUMAN` is now three statuses**: `SCRIPT_NEEDS_REVIEW` (approve accepts the script), `EVALUATION_FAILED`
  (nothing was scored: approve is refused unless you pass `--accept-unevaluated`; `improve` evaluates again) and
  `CLIPS_NEEDED` (approve resumes production). Older videos in `NEEDS_HUMAN` keep working.
- **`status` says what each waiting video needs from you.**

### Reliability

- **One `run` at a time** (`db/run.lock`, released by the operating system even after a crash).
- **A stage that fails 3 runs in a row is paused**, not retried on every run. `retry <id>` resumes it.
  New `pipeline.max_stage_failures`.
- **A status change and its event are one transaction.** Indexes on status, script versions and events. The database
  waits up to 30 s when another command is using it.
- **`settings.yaml` is validated at startup.**

### Speed and cost

- **Independent Claude calls run together** (`llm.parallel`, 3): the virality judge runs and the footage review batches.
- **The fact check is reused** while the script, title, thumbnail text and research are unchanged.
- **Unchanged clean shots are not reviewed again.**
- **Footage rounds 10 to 4** (`review.max_rounds`).
- **The estimate before the render has a 5-point margin** (`virality.pre_render_margin`); the finished video still
  needs the full score.
- **Shots render in parallel** (`render.workers`, 3). Measured gain is small; ffmpeg already used the cores.
- **Every Claude call is logged** to `llm_times.jsonl` with duration, tokens, cost when reported, and errors.

  Measured on video #3: the checks before the render went from about 30 minutes to about 4.

### Video quality

- **A Flow clip shorter than its line plays slowly across the line** (no slower than 0.45x). It froze on its last
  frame before.
- **Freeze detection reads ffmpeg's events in order.** A missing "freeze end" line used to shift every later pair
  and report freezes of up to 190 s that did not exist.
- **The channel intro is not counted as unexpected black.**
- **A Flow clip is reviewed against the prompt it was made from** (`ai_clips/prompts.json`).
- **Stock footage that passed review for a line stays passed** for that line.
- **Thumbnail text always fits**: the layout rules relax in steps; before, some texts crashed the run.

### Changed defaults at a glance

| Setting | Before | Now |
|---|---|---|
| `upload.publish_weekday`, `min_days_between`, `short_delay_days`, `playlists` | (next day), 0, 0, off | saturday, 6, 3, true |
| `format.target_minutes`, `min_minutes`, `max_minutes` (niche.yaml) | 14, 10, 18 | 9, 7, 12 |
| `scoring.improve_below` | 9 | 7 |
| `scoring.max_total_rewrites` | (none) | 6 |
| `scoring.criterion_minimums` | (none) | four criteria at 7 |
| `virality.auto_revise_rounds` | 1 | 0 |
| `virality.pre_render_margin` | (none) | 5 |
| `review.max_rounds` | 10 | 4 |
| `virality.judge_runs` | 2 | 3 |
| `pipeline.max_stage_failures` | (none) | 3 |
| `llm.parallel` | (none) | 3 |
| `render.workers` | (none) | 3 |

### Database

No table or column was changed or removed. Three indexes were added with `CREATE INDEX IF NOT EXISTS`.
To undo them: `DROP INDEX idx_videos_status; DROP INDEX idx_script_versions_video; DROP INDEX idx_events_video;`

### Not changed

- The publishing gate, the approval fingerprint and the eight mandatory gates.
- The scoring rubric and its weights.
- The research, idea, brief, title and thumbnail planning stages.

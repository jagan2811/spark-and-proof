# Script-aware visuals: report

Date: 2026-11-11. Why AI clip prompts and stock footage drifted away from the narration, what changed, and real
before-and-after output.

## The cause, in the code

Three separate faults, all producing the same symptom:

| # | Where | Fault |
|---|---|---|
| 1 | `stages/script.py` `flow_requests` | Each Flow prompt was written from **one sentence alone**: no title, no topic, no section, no neighbouring lines. "This episode suggests that a proof needs two things" has no visible subject on its own, so the model invented one. |
| 2 | `stages/script.py` `revisualize` | When stock footage couldn't cover a line, the new search note was written from that line alone, and the prompt **asked for "a clear real-world metaphor"** and forbade diagrams. That is where the mountains, sunrises and forest paths came from. |
| 3 | `stages/review.py` `REVIEW_RULES` | The footage reviewer passed any shot showing "a clear visual metaphor" for the line. A mountain is a clear metaphor for "a big unsolved problem", so it passed. |

There was **no check of a prompt before you made the clip**. The clip you saved was reviewed from **one frame per
shot**, against the prompt it was made from, so a clip faithful to an irrelevant prompt passed.

Flow is a manual step in this pipeline: the prompts go to `ai_clips/NEEDED.md` and you make the clips. So there are
no Flow job ids or API calls to track; "Gate 2" checks the clip you save.

## The new flow (`stages/visual_plan.py`)

```
whole script ──► video context (subject, domain, names, real objects, visual world, off-limits tropes)
                    │
line + the line before and after + section ──► scene card
   main subject · action · literal / explanatory / metaphorical · environment · required and forbidden elements · camera
                    │
prompt assembled in code, in a fixed order: subject and action, setting, elements in frame, camera, then style
                    │
Gate 1 ── a reviewer that didn't write it scores subject, action, context, accuracy, clarity, relevance;
          code decides: relevance ≥ 85, subject ≥ 8, accuracy ≥ 8, nothing misleading or unrelated,
          a metaphor only if it quotes the narration, no stock trope the script never mentions
                    │  fails: repaired with the reasons, at most 2 times; then listed for you, never as a ready prompt
NEEDED.md ──► you make the clip in Flow
                    │
Gate 2 ── 6 frames from the whole clip, checked against the scene card and the narration (and its neighbours):
          subject visible, action, elements, defects, unrelated or misleading content
                    │  fails: moved to ai_clips/rejected/, the line asks again with the reason; after 3, left to you
approved clip ──► footage review ──► render
```

Also fixed: `revisualize` gets the title and the lines either side, is told that tone words are not subjects, and any
new note containing a stock trope the script never mentions is refused. The footage reviewer counts a metaphor only
when the narration itself makes it. The writer's own visual notes are checked for the same tropes.

**Drift words** (`visual_plan.DEFAULTS["drift_words"]`): mountain, summit, climber, sunrise, horizon, fireworks,
celebration, skyline, forest, road, door, maze, puzzle, hourglass and others. One counts only when nothing in the
narration around the line, and nothing in the video's own context, mentions it. So "galaxy" is fine in an exoplanet
video, and "bridge" is fine when the line is about a bridge.

**Logging.** Every scene card, prompt (refused ones included), review score, decision and clip check is appended to
`_review/visual_log.jsonl`. Nothing in it is overwritten. Rejected clips are kept in `ai_clips/rejected/`.

**Settings** (`visuals` in `settings.yaml`): `min_relevance` 85, `min_subject` 8, `min_accuracy` 8,
`max_prompt_repairs` 2, `max_clip_attempts` 3, `clip_frames` 6.

## Before and after: real output

**Before:** prompts and notes the old code produced for video #3. **After:** a live run of the new code on the same
lines (2026-11-11, 5 lines, 229 seconds of Claude time, written to a scratch folder; the real video was not touched).

| Line | Narration | Before | After |
|---|---|---|---|
| 51 | "It is not a solution to the Riemann hypothesis" | stock note "mountain summit hidden in clouds" | the critical line in the complex plane, drawn as an open, dashed line that is never filled in |
| 73 | Wood: "the beginning, not the completion" | stock note "sunrise over horizon" | anonymous hands annotating a preprint; beyond it, far larger stacks not yet read |
| 91 | "a proof needs two things" | two metal puzzle pieces under a spotlight | a preprint page where the theorem statement and the chain of steps are set apart in turn |
| 84 | "all OpenAI's own figures... no independent audit" | three sealed boxes and an empty chair with an unused magnifying glass | three gauges for the three figures, each traced back to one source page, beside an audit checklist left blank |
| 19 | the history page's "300 / 719 = ~42%" | a glowing wall grid of tiles in an archive room | held for you after 3 attempts: the reviewer judged that document-shaped tiles could suggest papers rather than results |

The video context the run built named the right subject: "OpenAI's mass release of AI-generated maths preprints, and
the gap between machine-checked formalization and proofs confirmed by people". Its off-limits list began "Mountains,
climbers, summits; Sunrises and sunsets; Celebrations, confetti, trophies".

The same run exposed one bug in the new code, now fixed and tested: the drift rule matched "horizon" inside
"horizontal axes", which held line 51 back on its third attempt.

## Tests

19 tests in `tests/test_architecture.py`, all with stubbed Claude answers:

| Requested case | Test |
|---|---|
| 1. AI research paper never gets Everest (the permanent regression test) | `test_an_ai_paper_never_gets_an_everest_prompt`: the reviewer is stubbed to approve Everest, and the code still refuses it |
| 2, 3, 5, 6. Quantum vs climbing, cells vs galaxies, engineering vs fireworks, tone words keep the subject | `test_emotional_words_cannot_hijack_the_subject` (3 cases) |
| 4. Space keeps astronomy | `test_a_space_discovery_keeps_its_astronomical_visuals` |
| 7. Metaphors categorised and quoted from the script | `test_a_metaphor_must_come_from_the_script` |
| 8. Neighbouring context used | `test_scene_cards_see_the_whole_video_and_the_lines_either_side` |
| 9, 10. Bad prompts rejected, repairs re-checked and bounded | `test_a_low_relevance_score_is_refused_and_repairs_are_bounded`, `test_needed_md_holds_only_checked_prompts` |
| 11. Irrelevant clips rejected | `test_an_irrelevant_clip_is_rejected_and_its_line_asks_again_with_the_reason` |
| 12. Good clips not redone | `test_a_checked_clip_is_not_checked_or_remade_again` |
| 13. A failed clip is never a pass | `test_a_broken_clip_file_is_a_failure_not_a_pass` |
| Stock notes and reviewer | `test_stock_notes_never_drift_to_tropes_and_the_reviewer_doesnt_wave_them_through` (the real "mountain summit" note) |
| Whole words only | `test_drift_words_match_whole_words_only` (the real "horizontal axes" prompt) |
| Subject first | `test_subject_comes_first_and_style_last` |

## Not done, or not yet proven

- **Gate 2 has not run on a real clip.** It is tested with stubs and a generated test video.
- **The asset decision is partial.** Stock footage is still tried first and explainer cards are planned once per
  script, as before. A scene card can say a diagram would be better (`method: graphic`), but that is not yet turned
  into a card automatically.
- **Invented metaphors that use no trope word** (a glowing tile grid, sealed boxes) are caught only by the reviewer
  and by the rule that a metaphor must quote the narration, not by the word list.
- **Cost:** a request for clips now takes one context call (cached per script), one card call and one review call per
  attempt, plus one check per saved clip.

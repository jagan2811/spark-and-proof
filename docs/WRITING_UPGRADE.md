# Writing upgrade: report

Date: 2026-11-11. What the script-writing engine did before, what was actually wrong with the scripts it wrote, what
changed, and what is not yet proven.

## 1. What was already in place

Before this change the engine was already more than a single prompt. These parts stay as they were:

| Part | Where | What it does |
|---|---|---|
| Story framework | `config/niche.yaml` `storytelling.framework` | Spark, stakes, context, investigation, turning point, deeper explanation, limitations, proof; a flexible order, not a template |
| Approved brief first | `stages/brief.py` | Claims with sources and evidence levels, three story concepts, scored hooks, an outline with open loops and their payoffs |
| Writer rules | `stages/script.py` `SCRIPT_RULES` | The "next 30 seconds" goal, no greeting, open loops paid off, rhythm, pace and pauses per line, literal visual notes |
| Judge | `stages/scorer.py` `judge_once` | The eight weighted criteria (`config/scoring_rubric.yaml`), 2 independent runs, a quoted weakest line and a concrete fix per criterion |
| Curiosity audit | `scorer.curiosity_audit` | The six questions, every unpaid loop, flat stretches, and each 15-30 s segment scored on retention signals |
| Structure checks | `scorer.check_structure` | Spark and Proof headings, hook length, line length, near-duplicate lines, sources, outro, red lines |
| Bounded revision | `scorer.write_and_improve` | One consolidated plan per round, at most 3 rounds per run and 6 per video, regressions rejected, best version kept |
| Measured lessons | `analytics.lessons_for_writer` | Real retention and drop-offs of published videos, labelled as small samples |

So the brief's framework, retention analysis and revision workflow already existed. The work below targets what
was actually missing.

## 2. What was actually wrong

Evidence from the four scripts written so far and their reviews:

| Problem | Evidence |
|---|---|
| Stacked attributions that a single voice can't carry | Video #3, line 44: "He also said, according to Quanta and without having confirmed it firsthand, that..." (judge item D1) |
| Runs of expert quotes with no story between them | Video #3, 9:20-10:55: seven voices back to back (judge items D8, E1) |
| The same point made several times | Video #3: "it isn't a count of proofs" four times (judge item D10) |
| Mood footage over technical moments | Video #3: a mountain landscape under the "zero-free region" line (E4, F2) |
| Claims written from memory, no sources | Video #4: 62 of 72 claims unverifiable (fixed separately by the research stage) |
| Weak emotional and visual craft | Video #4's draft: emotional engagement 6, visual storytelling 6 |

What was **not** wrong: none of the four scripts uses stock AI phrases, question spam or the same sentence opening
over and over. I ran the new checks on all four: zero hits for those habits. Those checks are now a guard, not a
fix for something observed.

## 3. Root causes in the code

| Cause | Where |
|---|---|
| The writing style lived in three places (the writer's rules, `niche.yaml` tone, the rubric guides), and **the judge never saw it**: it judged against its own taste | `script._system`, `scorer.judge_once` |
| No rule about how to attribute a source or how many quotes may run together | `SCRIPT_RULES`, `niche.yaml` |
| No code check for writing habits, so they depended on judges noticing, and judges vary from run to run | `scorer.check_structure` |
| The writer never saw the checked web research, only the brief's one-line claims | `script.write` |
| Nothing kept videos from opening the same way: the writer never saw earlier openings | `script.write` |
| No pronunciation guidance: names like Iwatani or Weizenbaum go to the voice as written | `stages/voice.py` |
| The judge's scale (0-3 broken, 4-5 weak, 6 passable) differed from the channel's (0-2, 3-4, 5-6), and nothing told it not to reward drama | `scorer.judge_once` |

## 4. What changed

1. **`config/style_guide.md`: one style guide** read by the writer, every section rewrite and every judge run. It
   covers voice, story, openings, sentences, explaining (including how analogies must say where they stop being
   true), sources and quotes, emotion, accuracy, visuals, pronunciation, the ending, and banned habits. Edit that
   one file to change the channel's style.
2. **Writing habits checked in code** (`scorer._habits`), so they can't waver between judge runs:
   - stock AI phrases (blocking: a script that uses them is not approved);
   - the same formula transition more than twice;
   - three or more lines in a row starting with the same words;
   - more than 20% of lines being questions;
   - the same visual note on more than three lines;
   - stacked attributions (three or more in one sentence).

   Each names the lines, and each goes into the one consolidated revision plan.
3. **The writer gets the checked research** (exact wording, numbers, and which quotes were found on their pages) and
   **the openings of the last six videos**, with an instruction not to reuse their shape.
4. **Pronunciations.** The writer lists hard names with a respelling; the narrator (Kokoro) says the respelling,
   while captions and timings keep the real spelling. Adding one triggers a new recording; scripts without any keep
   their existing recording.
5. **The judge** uses the channel's 0-2 / 3-4 / 5-6 / 7 / 8 / 9 / 10 anchors and judges against the style guide.
   It is told that dramatic wording earns nothing unless it improves the story, that an accurate script without a
   twist loses nothing, and that a different way of writing it is not a weakness.

Not changed, on purpose: the rubric and its weights, the framework, the bounded revision loop, the 14-minute target.
Visual notes stay one search query per line, because the footage and Flow pipeline is built on that.

## 5. Before and after

The "before" lines are real. The "after" lines are **illustrations written by hand** to show the direction; they
were not produced by a live run of the upgraded engine.

**Stacked attribution** (video #3, line 44). Before:

> He also said, according to Quanta and without having confirmed it firsthand, that some formalizations appear to
> prove weaker statements than the papers claim.

Caught now by the attribution check. After (the judge's own suggested fix):

> Commelin also told Quanta, though he hadn't checked it himself, that some formalizations seem to prove weaker
> statements.

**The same point again** (video #3). Before: "None of these figures is a count of proven results", then "So 42% isn't
a count of proofs", then "And it isn't a count of proofs", then the final recap. The style guide now says: make each
point once; a callback must add something new. After: keep the second line, where the point lands; cut the first and
third; let the recap add the one thing still missing, that nobody has counted human-confirmed proofs.

**Mood footage** (video #3, the zero-free region). Before: visual note "mountain landscape at dawn". The style guide
now says a technical idea gets a diagram, a comparison or the real object. After: "complex plane, shaded region where
real part exceeds 7/8, labelled no zeros here".

**A fact stated too broadly** (video #4 draft). Before: "Only Blinky aims at your tile all the time." The fact check
marked it contradicted: Clyde aims at your tile too, when he is far away. After: "Only Blinky aims at your tile the
whole time the ghosts are chasing."

## 6. Tests

16 tests cover this upgrade and the parts it builds on. The requested scenarios, and where each is covered:

| # | Scenario | Test |
|---|---|---|
| 1, 2 | Strong opening, weak opening | `test_retention_segments_are_semantic_estimates_and_a_weak_opening_blocks` (existing); hook-length and first-line checks in `test_validate_names_each_broken_rule_and_line` |
| 3 | Repetitive writing | `test_repetitive_openings_formula_transitions_and_question_spam`, near-duplicate lines (existing) |
| 4, 5 | Curiosity loops, open-loop resolution | `test_unpaid_loops_and_failed_questions_block` (existing) |
| 6 | Story progression | the curiosity audit's segments (existing) |
| 7 | Natural spoken language | `test_stock_phrases_are_caught_and_block_approval`, `test_stacked_attribution_is_caught_on_the_real_line_the_judge_flagged`, `test_hard_names_are_respelled_for_the_voice_only` |
| 8 | Scientific accuracy preserved | `test_rewrites_that_regress_are_rejected` (a rewrite adding a factual problem is rejected), `test_the_writer_gets_the_checked_research_and_earlier_openings` |
| 9 | Visual directions | `test_the_same_visual_everywhere_is_flagged`; missing visual notes are mandatory (existing) |
| 10 | Target duration | length checks (existing); the real duration comes from the recorded voice |
| 11 | Payoff | `payoff_ending` minimum of 7 (`test_a_critical_criterion_under_seven_blocks_whatever_the_total`) |
| 12 | Revision regression | `test_a_rewrite_that_regresses_is_rejected` |
| 13 | Consistent style | `test_the_style_guide_reaches_the_writer_and_every_judge` |
| 14 | Maximum rewrites | `test_rewrites_cannot_loop_for_ever_within_a_run_or_across_runs` |
| 15 | Invalid LLM answers | `test_invalid_or_incomplete_judge_answers_are_failures`, `test_a_failed_judge_is_never_a_score_and_stops_the_loop` (existing) |

All Claude calls in these tests are stubs. Full suite: 237 passed.

## 7. Not yet known

- **Whether the scripts get better.** That needs a live script. Video #4 is the natural first one: `research 5`,
  then `improve 5` re-checks and, within its remaining rewrites, revises it with the style guide and research.
- **Cost.** The style guide adds about 1,300 words to every writer and judge prompt.
- **Whether the new checks are too strict on real scripts.** They passed all four existing scripts except the one
  line a judge had already flagged. The thresholds are in `scoring.rules` if they need tuning.

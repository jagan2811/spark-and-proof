# Titles and thumbnails

How packaging is made and checked. Studio's numbers for the first two videos (2.7% and 2.6% CTR on 1.5K and 1.1K
impressions) show packaging is part of the problem; see GROWTH_AUDIT.md.

**Since 2026-11-11:** backgrounds are no longer dimmed. The picture keeps its full brightness, and a soft shade goes
behind the text only when the area under it is bright (`metadata.text_scrim`). A dark source photo still makes a dark
thumbnail: prefer a bright, single-subject image.

## Titles (`stages/title_plan.py`)

1. **Analysis of the whole script:** the central topic, the audience's question, the most surprising discovery, the
   curiosity angle, the misconception it challenges, the payoff and the primary keyword.
2. **20 candidates** in the mix set by `niche.yaml` `packaging.title.mix`: curiosity, mystery, unexpected, how it
   works, consequence, counterintuitive. Each is scored on `packaging.title.scoring`, with its weakness, a better
   version, the script lines that deliver it, and a thumbnail idea.
3. **Rejected in code**, whatever their score:
   - too long, shouting, more than one exclamation mark, a banned phrase, an unsupported date, off-brand;
   - marked misleading, or not tied to script lines that deliver it;
   - within 80% of a title that already ranks for the same search (`competition`, the top 10 for 3 phrases).
4. **Ranked:** the top five become the title options, the recommended first. Three A/B pairs use different strategies.
   Measured results of earlier titles, by strategy, go into the prompt as a small sample.

## Thumbnails (`stages/thumbnail_plan.py`, `stages/metadata.py`)

1. **5 concepts** from the whole script, each with an approach (mystery, scale, consequence...), the text (2-5 words),
   the central idea, an image prompt, and scores.
2. **The recommended concept and two alternatives** become thumbnails, each on its own image if you saved
   `thumb_concept_<n>.jpg`, otherwise on `thumb_custom.jpg`.
3. **The mobile check** (`mobile_check`): the text is tested at phone size.
4. **The honesty check:** the virality checklist's packaging items (B1-B8) and the "honest" gate judge title and
   thumbnail together. A thumbnail that misleads blocks the upload; video #3's exploding tower did, until you replaced it.

## Rules to keep

- The title and thumbnail each carry a different part of the promise; together they make the reason to click.
- The first 10 seconds must confirm the click. The two steepest falls measured so far came in the first 10 seconds.
- Packaging scores rank options; they are not CTR predictions and never override a failed gate.
- Use YouTube Studio's Test & Compare for the A/B pairs. Judge only after enough impressions (thousands, not dozens),
  and change one thing at a time.

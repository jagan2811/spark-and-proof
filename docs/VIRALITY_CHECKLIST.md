# YouTube Video Virality Score Checklist

**Purpose:** Evaluate a 10-minute faceless technology-explainer video before publishing, then compare the prediction with real YouTube Analytics after publication.

> **Important:** This is an internal production-quality framework, not YouTube's official scoring system. No checklist or score can guarantee virality, views, or recommendations.

## 1. Scoring overview

| Category | Maximum points |
|---|---:|
| Topic virality potential | 15 |
| Title and thumbnail | 15 |
| Opening hook | 15 |
| Narration and storytelling | 20 |
| Audience-retention potential | 15 |
| Video production quality | 10 |
| Engagement and shareability | 10 |
| **Total** | **100** |

### Score interpretation

| Score | Decision |
|---:|---|
| 90–100 | Excellent — ready for final review |
| 80–89 | Strong — minor improvements |
| 70–79 | Needs improvement |
| 50–69 | Major revisions required |
| 0–49 | Reject — rework the video |

**Format (read by ytauto/stages/virality.py; keep it when editing):** every category heading is `### <ID>. <name> — <points> points`, followed by `*Fixed by: script | packaging | production | research | human*`. Every item is `- [ ] **<ID>** <text>`; IDs are stable, so reword or reorder items freely but never reuse an ID. Optional tags after the text: `_(N/A: no music)_` (the only case an item may be not applicable), `_(after render)_` (needs the finished video), `_(critical)_` (judges disagreeing on it needs a human). Every gate is `- [ ] **gate:<id>** <text>` and must have a check in code; a gate without one fails validation.

**Scoring method:** Award points for each satisfied checklist item. Divide each category's maximum points equally among its items, or use a consistent reviewer rubric. Do not mark an item complete merely because the video-generation process attempted it; inspect the final rendered video.

---

## 2. Pre-publishing checklist

### A. Topic virality potential — 15 points

*Fixed by: research*

- [ ] **A1** Topic has strong audience interest.
- [ ] **A2** Topic is relevant to current technology trends.
- [ ] **A3** Topic appeals to a broad audience, not only specialists.
- [ ] **A4** Topic has an interesting or surprising angle.
- [ ] **A5** Topic has potential to generate discussion.
- [ ] **A6** Similar videos demonstrate audience demand.
- [ ] **A7** Topic offers something meaningfully different from competing videos.

### B. Title and thumbnail — 15 points

*Fixed by: packaging*

- [ ] **B1** Title creates curiosity.
- [ ] **B2** Title communicates a clear benefit or interesting question.
- [ ] **B3** Thumbnail immediately attracts attention.
- [ ] **B4** Thumbnail is understandable within two seconds.
- [ ] **B5** Thumbnail has strong contrast and readable text.
- [ ] **B6** Title and thumbnail complement one another rather than repeat the same message.
- [ ] **B7** Title and thumbnail are compelling without being misleading. _(critical)_
- [ ] **B8** Thumbnail is legible on a mobile screen.

### C. Opening hook — 15 points

*Fixed by: script*

- [ ] **C1** First five seconds grab attention.
- [ ] **C2** Opening creates a curiosity gap.
- [ ] **C3** Opening uses a surprising fact, question, mystery, or compelling moment.
- [ ] **C4** Viewers are given a clear reason to continue watching.
- [ ] **C5** Opening avoids unnecessary greetings and introductions.
- [ ] **C6** Opening does not reveal the entire story too early.
- [ ] **C7** First 30 seconds establish a compelling promise that the video fulfills.
- [ ] **C8** Opening starts on the conflict or surprise, not on background or on what is missing, and no question in the first 30 seconds is left hanging without a concrete answer or promise right after it.

### D. Narration and storytelling — 20 points

*Fixed by: script*

- [ ] **D1** Narration has a natural rhythm.
- [ ] **D2** Voice modulation is dynamic and expressive. _(after render)_
- [ ] **D3** Pacing changes to suit the story.
- [ ] **D4** Strategic pauses build suspense.
- [ ] **D5** Important words and ideas receive appropriate emphasis. _(after render)_
- [ ] **D6** Storytelling maintains curiosity throughout the video.
- [ ] **D7** Each section introduces new information or advances the story.
- [ ] **D8** The script uses storytelling rather than simply listing facts.
- [ ] **D9** Transitions between scenes and sections feel natural.
- [ ] **D10** Repetitive explanations and filler are removed.
- [ ] **D11** The narration creates anticipation for what comes next.
- [ ] **D12** The ending delivers a satisfying payoff and fulfills the opening promise.

### E. Audience-retention potential — 15 points

*Fixed by: script*

- [ ] **E1** No boring or unnecessary sections remain.
- [ ] **E2** The video regularly introduces a new visual, question, discovery, or development where appropriate.
- [ ] **E3** Pattern interrupts are used thoughtfully to renew attention.
- [ ] **E4** Visuals support and clarify the narration.
- [ ] **E5** No excessively long static shots without a storytelling purpose.
- [ ] **E6** The video maintains storytelling momentum.
- [ ] **E7** Interesting discoveries or developments are distributed throughout the video.
- [ ] **E8** Transitions help viewers follow the story and maintain interest.
- [ ] **E9** The final section provides a worthwhile payoff.

### F. Video production quality — 10 points

*Fixed by: production*

- [ ] **F1** Visuals are high quality and relevant.
- [ ] **F2** No mismatched or irrelevant footage remains.
- [ ] **F3** Background music supports the mood and is properly licensed. _(N/A: no music)_
- [ ] **F4** Narration is clear and free from distracting distortion. _(after render)_
- [ ] **F5** Background music does not overpower narration. _(N/A: no music)_ _(after render)_
- [ ] **F6** Captions are accurate and synchronized. _(after render)_
- [ ] **F7** No rendering glitches, unintended black frames, or corrupted scenes. _(after render)_
- [ ] **F8** Transitions and visual style are consistent.

### G. Engagement and shareability — 10 points

*Fixed by: script*

- [ ] **G1** Content includes memorable information or insights.
- [ ] **G2** Viewers have a genuine reason to share the video.
- [ ] **G3** Content has potential to generate meaningful discussion.
- [ ] **G4** The video gives viewers something interesting to talk about.
- [ ] **G5** The video ends with a memorable takeaway.

---

## 3. Mandatory publishing gates

A high numerical score must not override a critical failure. The following are **hard gates**:

- [ ] **gate:facts** Factual claims have been checked against reliable sources.
- [ ] **gate:licences** Copyright, licensing, and permissions for footage, images, music, and other assets have been checked.
- [ ] **gate:honest** The video does not contain deceptive claims, fabricated evidence, or misleading packaging.
- [ ] **gate:disclosure** Required disclosure for realistic altered or synthetic content has been assessed and applied where applicable.
- [ ] **gate:inspected** The final rendered video has been watched or systematically inspected from beginning to end.
- [ ] **gate:technical** Audio, subtitles, visuals, and export settings have been checked.
- [ ] **gate:settings** Title, thumbnail, description, audience settings, and visibility settings are correct.
- [ ] **gate:human_approval** A human reviewer has approved the final upload.

**If any critical gate fails, block publication regardless of the score.** Correct the issue, regenerate or edit the affected material, and inspect the final render again.

## 4. Automated review and revision workflow

1. **Research the topic:** Assess audience demand, competition, timeliness, and the story angle.
2. **Create the script:** Write a curiosity-driven script for the intended video duration.
3. **Review the script:** Check factual accuracy, originality, hook strength, narrative structure, pacing, rhythm, suspense, and payoff.
4. **Revise the script:** Rewrite weak sections before generating the video.
5. **Generate the video:** Create scenes, narration, music, captions, and transitions.
6. **Inspect the rendered video:** Evaluate every checklist item against the actual output, not just the script or generation prompts.
7. **Calculate the pre-publish score:** Score all seven categories out of 100.
8. **Fix weak areas:** Revise the script, narration, scenes, editing, title, or thumbnail as needed.
9. **Regenerate and recheck:** Inspect the complete updated render and recalculate the score.
10. **Apply publishing gates:** Block publication if any mandatory gate fails.
11. **Obtain human approval:** Publish only after final approval.

### Suggested automated decision logic

- **90–100:** Pass the score threshold; proceed to mandatory gates and human review.
- **80–89:** Pass the score threshold; make worthwhile improvements, then review.
- **70–79:** Revise weak categories and reassess.
- **50–69:** Require substantial revision and a full recheck.
- **0–49:** Reject the current version and rework the concept or production.
- **Any mandatory gate failure:** Block publication until resolved.

Do not regenerate the entire video automatically for every minor issue. Identify the failed section, revise the relevant asset, and then inspect the complete final render to ensure continuity and quality.

---

## 5. Post-publishing performance review

The pre-publish score is a prediction based on content and production quality. It is not evidence that viewers will respond as predicted. After publication, use YouTube Studio Analytics to evaluate actual audience behavior.

| Metric | What it helps assess |
|---|---|
| Impressions | How often YouTube showed the thumbnail |
| Impressions click-through rate (CTR) | How often measured impressions led to views |
| First 30-second retention | Whether the opening met viewer expectations |
| Average view duration (AVD) | How long viewers watched on average |
| Average percentage viewed | What proportion of the video viewers watched on average |
| Watch time | Total time viewers spent watching |
| Shares | Whether viewers chose to share the video |
| Subscribers gained | Whether the video helped build the channel |
| Returning viewers | Whether viewers came back to the channel |

### Suggested initial targets for a 10-minute video

These are planning benchmarks only, not official YouTube thresholds or guarantees. Compare results with the channel's own videos, traffic sources, audience, and video lengths.

| Metric | Initial working target | Strong working target |
|---|---:|---:|
| CTR | 4–6% | 7–10% |
| First 30-second retention | 60% | 70%+ |
| Average percentage viewed | 35% | 50%+ |
| Average view duration | 3:30 | 5:00+ |
| Like rate | 3% | 5%+ |
| Share rate | 0.5% | 1%+ |

Do not treat these values as universal benchmarks. CTR varies with audience, traffic source, impressions, and topic. Review retention in context and compare similar videos.

### Suggested review schedule

| Time after publishing | Review |
|---|---|
| 1–6 hours | Initial impressions, CTR, and technical issues |
| 24 hours | CTR, views, retention, and traffic sources |
| 48 hours | Audience-retention graph and viewer drop-off points |
| 7 days | Watch time, subscribers gained, and shares |
| 28 days | Overall performance and comparison with other channel videos |

Some Analytics reports, including audience-retention data, may take time to process. Avoid making major decisions from a tiny or immature data sample.

---

## 6. Keep two separate scores

### Pre-publish Virality Score

A predictive internal assessment out of 100, based on the seven checklist categories.

### Post-publish Performance Review

An evidence-based review of actual YouTube Analytics data, including CTR, retention, watch time, shares, and subscribers gained.

Keep these separate. Do not retroactively change the pre-publish score to match the video's results. Instead, compare the prediction with actual performance and use the differences to improve future evaluations.

## 7. Learning loop

After each video:

- [ ] Identify where viewers leave the video.
- [ ] Identify which sections retain attention.
- [ ] Review whether the title and thumbnail attracted the intended audience.
- [ ] Identify which topics and storytelling approaches performed well.
- [ ] Compare performance with similar videos on the channel.
- [ ] Record lessons for future scripts, hooks, narration, editing, and thumbnails.
- [ ] Update the internal scoring rubric only when repeated evidence supports a change.

---

## 8. Official YouTube references

Use current official guidance when implementing the workflow:

- [YouTube recommendation system guidance](https://support.google.com/youtube/answer/16559650)
- [Understand your YouTube video reach](https://support.google.com/youtube/answer/9314486)
- [Measure key moments for audience retention](https://support.google.com/youtube/answer/9314415)
- [YouTube channel monetization policies](https://support.google.com/youtube/answer/1311392)
- [Disclose altered or synthetic content](https://support.google.com/youtube/answer/14328491)
- [YouTube copyright basics](https://support.google.com/youtube/answer/2797466)

---

## Final instruction for the video-production system

Treat this document as the mandatory pre-publishing quality-control checklist. Evaluate the actual rendered video against every applicable item, calculate the internal score out of 100, identify failed criteria, and revise the relevant sections. Re-render and inspect the complete video after corrections. Never publish if a mandatory publishing gate fails. Require human approval before the final upload.

**The objective is not to game YouTube's algorithm. It is to consistently create original, accurate, compelling videos that viewers choose to click, enjoy watching, and want to share.**

# Growth audit: why three videos got about 230 views

Date: 2026-11-11. Every number below was read from the YouTube Data and Analytics APIs on that date, except where it
says otherwise. Nothing is estimated.

## The channel

| | |
|---|---|
| Subscribers | 3 |
| Videos | 3 (1, 3 and 10 November) |
| Total views | 217 on the channel page; 229 summed per video |

## The three videos

| | #1 Burj Khalifa | #2 Alligator | #3 OpenAI maths |
|---|---|---|---|
| Title | Why You Can't Pump Water Straight Up the Burj Khalifa | What Eats an Alligator 2,000 Metres Down? | OpenAI released 722 maths papers. How many are proofs? |
| Length | 15:08 | 12:49 | 13:33 |
| Age | 10 days | 8 days | 1 day |
| Views | 152 | 66 | 11 |
| Average view | 3:55 (26% viewed) | 3:25 (27%) | not processed yet |
| Subscribers gained | 2 | 1 | – |
| Impressions, CTR | **not available from the API** | **not available** | – |
| Traffic | browse 51%, suggested 34%, external 7%, **search 4%** | suggested 43%, browse 41%, channel 8%, **search 2%** | – |
| Retention at 10% / 25% / 50% / end | 43% / 32% / 22% / 13% | 51% / 37% / 24% / 12% | – |
| **Better than this share of similar-length YouTube videos**, at 10% / 25% / 50% | **35% / 20% / 8%** | **31% / 13% / 9%** | – |

The last row is YouTube's own `relativeRetentionPerformance`: 0.5 means typical for a video of that length.

## Diagnosis

**1. The channel is at the very start, and that alone explains much of the total.** Three videos, three subscribers,
ten days. YouTube shows a new channel's video to a small test audience and widens it if those viewers stay. About 150
views on a first video is a normal starting point, not proof that something is broken. Video #3 is one day old and
nothing can be concluded about it yet.

**2. The strongest measured problem is retention, on both videos with data.** By the midpoint, both videos keep fewer
viewers than over 90% of YouTube videos of similar length, and they are already in the bottom third at 10%. That is
the signal YouTube uses to decide whether to show a video to more people, so weak retention also limits distribution.
Caveat: 152 and 66 views are small samples; the agreement between the two videos is what makes it worth acting on.

**3. Where viewers leave.** The steepest falls are in the first minute:

| Video | Time | Fall | Line playing |
|---|---|---|---|
| #1 | 0:09 | 17 points | "Like 570 metres under the sea." |
| #1 | 0:18 | 13 points | "How do engineers know it works, and why is the answer on your roof?" |
| #1 | 0:45 | 7 points | "And by the end, you'll know why the top-floor shower in your own building..." |
| #2 | 0:07 | 12 points | "Within a day, one was under attack. Weeks later, another was bare bones." |
| #2 | 0:23 | 7 points | "By the end, you'll know who showed up, how fast, and why the deep is never really empty." |
| #2 | 0:38 | 7 points | "NOAA notes that sunlight can reach about a thousand metres at most..." |

Both videos have a **"By the end, you'll know..." line inside a drop**. The writer was told to write it: the story
framework's "stakes" beat said "what the viewer will understand by the end". Fixed (see below).

**4. Search brings almost nothing:** 4% and 2% of views. The titles are curiosity titles, not things people search
for. That's a choice, not an error, but it means every view depends on browse and suggested, which depend on retention.

**5. Topic demand was measured partly from Shorts.** Video #1's demand signals were two Shorts (1:32 and 1:01). Video
#4's (Pac-Man) is a single 50-second Short with 4.57M views. A Short's views say little about appetite for a 14-minute
documentary, yet their huge views-per-subscriber ratios made those topics look like big opportunities. Fixed.

**6. Packaging: CTR is low, on enough impressions to count** (YouTube Studio, lifetime, read 2026-11-11):

| | Impressions | CTR | Views | Unique viewers |
|---|---|---|---|---|
| #1 | 1.5K | 2.7% | 152 | 66 |
| #2 | 1.1K | 2.6% | 66 | 37 |

- **YouTube tested each video on day one and then stopped.** Impressions jump to about 1,200 and 900 within the
  first day and barely grow after. The first-day audience didn't click or stay enough to earn more.
- **About 40 and 29 views came from impressions** (impressions x CTR). The rest came from links, the channel page and
  repeat plays: 152 views from 66 people is 2.3 views per person. Some of those repeat views are probably your own
  checks, which would also pull the retention curves down. Treat the retention numbers as rough.
- **Both thumbnails are dark.** The pipeline dimmed every stock background to 55% brightness, and both photos were dark
  already (a night skyline, a murky swamp). Fixed: the picture keeps full brightness and only the text gets a shade,
  when the area under it is bright. The gain on these two photos is modest because the photos themselves are dark.
- **"NO PIPE SEES 57 BAR"** needs the viewer to know what a bar is to make sense in one second. "THE THIRD ONE
  VANISHED" is clearer.
- **Video #3 uses your bright custom image.** Its CTR at 7 days is a first, informal comparison: one video, so a hint,
  not proof.

### By category

| Category | Verdict | Evidence |
|---|---|---|
| A. Distribution | Likely, mostly channel stage | 3 subscribers; browse and suggested only; search 2-4% |
| B. Packaging | **Yes** | 2.7% and 2.6% CTR on 1.5K and 1.1K impressions; dark, dimmed thumbnails; impressions stop after day one |
| C. Opening | **Yes** | bottom third of similar videos at 10%; 12-17 point falls within 10 seconds; roadmap lines inside drops |
| D. Storytelling | **Yes** | bottom 10% of similar videos by the midpoint on both videos |
| E. Content-market fit | Possible | topics chosen from Shorts signals; one from a single Short |
| F. Production | Not measured by viewers yet | the checklist flagged generic footage on #3; fixed for future videos (docs/VISUALS.md) |

## What changed

| Fix | Why (evidence) | Where |
|---|---|---|
| The writer is no longer told to announce "what the viewer will understand by the end"; such lines are now a blocking banned phrase | Both roadmap lines sit in measured drops | `config/niche.yaml`, `config/style_guide.md`, `scorer` banned phrases |
| Shorts (3 minutes or less) no longer count as demand for a documentary | The demand behind videos #1 and #4 was Shorts | `ideas.find_outliers`, `ideas.min_signal_seconds` |
| Each signal records its age and views per day | Total views alone favour old videos | `ideas.find_outliers` |
| An idea backed by fewer than 2 channels is flagged `thin_demand` and not recommended | Video #4's idea rests on one Short from one channel | `topics.verdict`, `topic_scoring.min_signal_channels` |
| Missing analytics are stored as unknown, never as zero | `fetch` used to fill an empty report with zeros | `analytics.fetch` |
| Traffic sources and relative retention are collected with every snapshot | Neither was collected; both decided this diagnosis | `analytics.fetch` |
| A funnel diagnosis per video, with sample-size limits (100 views, 1,000 impressions, 48 hours) | So low numbers are never over-read | `analytics.diagnose`, `performance.md`, `python -m ytauto diagnose` |
| `python -m ytauto studio <id> --impressions N --ctr X` records Studio's numbers | The API won't provide them | CLI |
| The diagnosis names packaging when CTR is under 4% on 1,000+ impressions | Videos #1 and #2 | `analytics.diagnose` |
| Thumbnails are no longer dimmed; a shade goes behind the text only where needed | Both thumbnails were dimmed to 55% | `metadata.thumbnails`, `metadata.text_scrim`, `pipeline` |
| Video #3's publish time corrected from YouTube's record, and checked automatically from now on | It still held the scheduled slot | `analytics.collect`, `actual_publish` |

## What I did not change, and why

- **The title and thumbnail engines.** They already generate 20 scored titles in six strategies, 5 thumbnail concepts
  with a mobile-size check, and A/B pairs (`title_plan.py`, `thumbnail_plan.py`). There's no CTR data showing they're
  the bottleneck, and rebuilding them blind would be guessing. Record the Studio numbers first.
- **The packaging score, the packaging-first workflow, a review screen and experiment tracking** from the brief. They
  are larger projects whose value depends on the CTR question above. The current review gate is
  `approve <id> --title N --thumb N`, after you watch the video.
- **Video length.** At 26% viewed, the average viewer watches about 3.5-4 minutes of a 13-15 minute video. Relative
  retention already compares with videos of similar length, so length isn't an excuse. A shorter format (8-10 minutes)
  is worth one deliberate experiment, not a blind change.

## What to do next

1. **Packaging and openings together.** Both are now evidenced. For the next video:
   - a bright, single-subject thumbnail image (your own, as on video #3, or a concept image from `thumbnail_plan.md`);
   - thumbnail words a newcomer understands in one second;
   - an opening whose first 10 seconds already pay something off, with no roadmap line.
2. **Judge video #3 at 7 days**, not before, and record its Studio numbers with `python -m ytauto studio 6 ...`.
3. **Don't re-watch your own published videos** more than needed: every replay counts as a view and pulls down the
   retention you are trying to measure. Watch the local `final.mp4` instead.
4. **Pick the next topic from long-form demand** across at least two channels (now enforced).

# Analytics feedback

How published videos are measured and how the results reach future videos.

## What is collected

`analytics.collect` runs at the end of every `python -m ytauto run`. For each published video it takes a snapshot at
6 h, 24 h, 48 h, 7 days and 28 days after its real publish time (`analytics.SNAPSHOTS`). Each snapshot is lifetime to
that moment, so videos are compared at the same age (7 days with 7 days).

| Field | Source | When missing |
|---|---|---|
| views, watch time, average view duration and percentage, subscribers, likes, comments, shares | Analytics API | `None`, and `analytics_ready: false`; never 0 |
| live views, likes, comments | Data API (Analytics lags 1-2 days) | – |
| impressions, CTR | Analytics API, **not offered to this channel** | `impressions_source` says so; record them from Studio |
| traffic sources (browse, suggested, search, external...) | Analytics API | `None` |
| retention curve | Analytics API | `[]` |
| relative retention (vs YouTube videos of similar length; 0.5 = median) | Analytics API | `[]` |

If a video was made public by hand before or after its scheduled slot, its real publish time is read from YouTube
before the first snapshot.

**Late snapshots** (since 2026-11-13): a snapshot collected more than 6 hours after its age (the PC was off, runs
paused) is measured from the publish date to the snapshot's own age, not to today, and without today's live counts.
Each snapshot stores `collected_late` and `window_end`. Analytics works in whole days, so 6h and 24h are approximate
either way.

## Recording Studio numbers

```
python -m ytauto studio <id> --impressions 4200 --ctr 3.1
```

Use lifetime numbers from Studio's Reach tab. They are stored with the date, used by the diagnosis, and shown in
`performance.md`.

## The funnel diagnosis

`python -m ytauto diagnose` (and the "Where it loses people" section of each `performance.md`):

| Evidence | Stage named |
|---|---|
| Fewer than 1,000 impressions | A. distribution (and CTR is not judged) |
| Search under 10% of views | A. distribution (search intent) |
| Relative retention under 0.40 at 10% of the video | C. opening |
| Relative retention under 0.30 at the midpoint | D. storytelling |

It refuses to conclude when the evidence is too thin, and says so:

- **under 48 hours:** YouTube is still testing the video;
- **under 100 views:** the retention curve's shape is noise;
- **under 1,000 impressions:** CTR is noise.

Confidence is "medium" only with at least 100 views and 1,000 impressions; otherwise "low".

## How results reach future videos

- **The writer and the brief** get the measured results of published videos (`analytics.lessons_for_writer`): views,
  share watched, CTR when known (the Studio numbers you recorded, else the API's), first-30-second retention, the steepest drop-offs with the line that was playing, and
  the title and thumbnail approach used. These are labelled as small samples.
- **The title planner** gets earlier titles' measured results by strategy (`title_plan.measured_titles`).
- **The lessons log** (`docs/LESSONS.md`): 2-5 lessons written from each 7-day and 28-day review, only when the video
  has at least `analytics.min_views` (100) views. Prompts get whole entries only, newest first, from videos above that
  floor (`analytics.lessons_entries`, `analytics.lessons_chars`; `analytics.lessons_for_prompt`).
- **`python -m ytauto report`**: views against the channel median, per pillar, and whether each rubric criterion
  tracks retention (it needs 10 or more videos before that means anything).

Pre-publication scores are never changed by results.

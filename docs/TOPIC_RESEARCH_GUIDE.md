# Topic research guide

How ideas are found and ranked (`stages/ideas.py`, `stages/topics.py`), and what changed after the growth audit.

## How demand is measured

1. **Searches** (`ideas.search_plan`): each pillar's search terms and the discovery categories, interleaved, up to
   `ideas.max_searches` (100 quota units each), over the last `ideas.lookback_days` days.
2. **Outliers** (`ideas.find_outliers`): a video counts when its views reach `ideas.outlier_ratio` times its channel's
   subscribers. Comparing views with the channel's own size is what lets a small channel's hit count as much as a large
   channel's.
   - **Shorts don't count** (`ideas.min_signal_seconds`, 180). A Short's views say little about demand for a long
     documentary. Before this, videos #1 and #4 were chosen on Shorts signals.
   - **Hidden subscriber counts don't count**: the ratio would be meaningless.
   - Each signal records its **age in days and views per day**, so an old video's total doesn't pass for current interest.
3. **Ideas** (`ideas.propose`): Claude proposes ideas grounded in the signals, each with a central question, a story
   angle and one pillar. Red lines and repeats of earlier videos are dropped in code.
4. **Topic score** (`topics.verdict`): curiosity, research credibility, storytelling, novelty, visuals, relevance,
   evergreen value and timeliness, weighted in `config/niche.yaml` `topic_scoring`. An idea is **not recommended** when:
   - its research credibility is under `min_research_credibility`;
   - it has no research signal or central question;
   - **fewer than `min_signal_channels` (2) different channels** show demand for it. One viral video is luck.

The topic score is kept separate from script quality and from the virality score, and it is not a view prediction.

## What is still missing

- **Competitor analysis per idea** (their titles, thumbnails, hooks and angles) happens only at the title stage
  (`title_plan.competition`, the top 10 results for 3 search phrases), not when the idea is chosen.
- **Search demand.** The YouTube API has no search-volume data, and search brought 2-4% of views so far.
- **The topic score weights** have not been calibrated against results; that needs about 10 or more videos with data.

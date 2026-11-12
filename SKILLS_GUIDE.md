# Spark and Proof: guide to the 11 YouTube skills

How to use the `youtube-agent` skills (installed in `C:\Users\Jagadeesan\.claude\skills`) together
with this project's automation pipeline, from the idea to the weekly review.

## Before you start

- **How to run a skill:** type its command in a Claude Code session, followed by what you want, for
  example `/yt-script why GPS needs Einstein`. You can also just ask in plain words ("find what's
  working in my niche") and Claude picks the matching skill.
- **Voice file:** every skill reads `C:\Users\Jagadeesan\.claude\youtube\voice.md`, which defines
  the Spark and Proof voice, format and banned words. Keep it up to date. After your first three
  videos are live, replace the sample passage in it with their transcripts.
- **Python tools:** six skills include a small Python tool that needs no extra installs. Claude runs
  them for you; you can also run them yourself from a terminal (commands below).
- **Nothing publishes itself.** Every skill ends with something for you to copy and the question
  "ship it, or change it?". Uploading stays with you or the pipeline's approval step.
- **Files the pipeline already gives you,** in `D:\Youtube\media\<video id>\`:
  - `captions.srt`: the transcript with timings. This is the input for `/yt-chapters`, `/yt-shorts` and `/yt-edit`.
  - `final.mp4`, `thumb_1.jpg` to `thumb_3.jpg`, and `upload_plan.json`.

## The skills at a glance

| Stage | Skill | Give it | Get back |
| --- | --- | --- | --- |
| Research | `/yt-viral` | Your niche, or a list of channels and videos | Videos ranked by how far each beat its own channel, and the pattern they share |
| Planning | `/yt-plan` | Hours available this week, what's half-made | A week: 1 main video, 1 quick one, 3 Shorts |
| Writing | `/yt-script` | One idea | 5 hooks, the best 2 scored, then a beat-by-beat script with on-screen notes |
| Packaging | `/yt-package` | The topic or a draft title | 10 titles checked, the top 3, and a thumbnail brief |
| Search | `/yt-seo` | The finished script or video | Description, a few tags, the 3 searches it should rank for |
| Chapters | `/yt-chapters` | `captions.srt` | Chapters that meet YouTube's rules |
| Editing | `/yt-edit` | A transcript with timings | A list of cuts (dead air, filler, retakes) |
| Shorts | `/yt-shorts` | A long video's `captions.srt` | Up to 5 standalone clips, each with a new first line |
| After upload | `/yt-retention` | The retention CSV from YouTube Studio | Where viewers left, what was said there, the one fix |
| After upload | `/yt-comment` | Pasted comments | Comments sorted into 4 groups, short replies, which one to pin |
| Monthly | `/yt-audit` | Your channel link | The single biggest fix, 3 things working, what not to do yet |

## A video from start to finish

### 1. Find the idea: `/yt-viral`

Finds videos that did far better than their own channel usually does, so you study ideas rather
than big channels.

Example prompt:
```text
/yt-viral Find what's working in science explainers right now. Check Kurzgesagt, Veritasium,
Cleo Abram, Real Engineering, Asianometry and There's An AI For That. Collect at least 6 recent
videos per channel from their public pages, then rank by multiple.
```

- It needs **at least 4 videos per channel**, otherwise there's no fair baseline and it skips that channel.
- The "formula" it names is a judgement about the title's wording, not a reason the video did well.
- The pipeline's `python -m ytauto ideas` does similar research automatically. Use `/yt-viral` when
  you want to dig into one competitor or one topic by hand.

Run the tool yourself:
```bash
python3 C:\Users\Jagadeesan\.claude\skills\yt-viral\swipe.py collected.json --min 2.0
```

### 2. Plan the week: `/yt-plan`

```text
/yt-plan I have 6 hours this week. Video #3 (how GPS works) is scripted and approved.
Plan the week for Spark and Proof.
```

It asks two things first: how many hours you really have, and what already exists. Expect three
uploads a week, not seven. For a faceless pipeline, "hours" means your review time, not filming.

### 3. Write or improve the script: `/yt-script`

The pipeline writes scripts automatically (`python -m ytauto run`). Use `/yt-script` to:
- get extra hook options for a script the pipeline scored low (status `SCRIPT_NEEDS_REVIEW`),
- or write a script by hand for an idea you care about.

```text
/yt-script Why does GPS need Einstein's relativity? Spark and Proof format, 14 minutes.
```

You get 5 hooks, the best 2 with their scores, and the script beat by beat with
`[ON SCREEN: ...]` notes and a runtime estimate. Score your own hook:
```bash
python3 C:\Users\Jagadeesan\.claude\skills\yt-script\hookscore.py --hook "your opening line"
```
The score is a rough guide based on wording: a low score means look again, a high score is not a promise.

**Spark and Proof rule:** the hook must be **The Spark**, one surprising question. The script still
needs to end with **The Proof** section and the fixed outro line. The pipeline's scorer checks this;
check it yourself for hand-written scripts.

### 4. Title and thumbnail: `/yt-package`

At the final review (status `READY_FOR_REVIEW`), compare the pipeline's 5 titles with these:
```text
/yt-package Video about how GPS uses atomic clocks and relativity. Our current title:
"How GPS Knows Where You Are". Thumbnail text: "CLOCKS IN SPACE".
```

It checks:
- title length (60 characters for desktop, 40 for mobile),
- vague words,
- whether there's a number, name or date,
- that the thumbnail text doesn't repeat the title,
- at most 3 words on the thumbnail.

Then approve with your choice:
```bash
python -m ytauto approve 3 --title 2 --thumb 1
```

Check a title yourself:
```bash
python3 C:\Users\Jagadeesan\.claude\skills\yt-package\title.py --title "How GPS Knows Where You Are to 3 Metres" --thumb "CLOCKS IN SPACE"
```

### 5. Description, chapters, search: `/yt-seo` and `/yt-chapters`

The pipeline already writes a description with chapters, sources and your tagline. Use these skills
to improve it for evergreen topics people search for, like "how does GPS work":

```text
/yt-chapters Use D:\Youtube\media\00003\captions.srt
/yt-seo Write the description for video 3 (how GPS works). It's evergreen; aim at search.
```

- Chapters need: first one at 00:00, at least 3, each at least 10 seconds. The tool checks all three.
- Rename every chapter it suggests. Its titles are just topic words, so make each a short promise.
- Tags matter little. The skill keeps them few (spellings and names people actually type).

### 6. Editing: `/yt-edit` (rarely needed for this channel)

Built for recorded voices: it finds pauses, "um"s and restarted sentences. With an AI narrator,
there's little to cut. Use it if you ever record your own voice, or to check a long `captions.srt`
for repeated sentences.

```bash
python3 C:\Users\Jagadeesan\.claude\skills\yt-edit\deadair.py D:\Youtube\media\00003\captions.srt
```

### 7. Shorts from each long video: `/yt-shorts`

```text
/yt-shorts Find the Shorts in D:\Youtube\media\00003\captions.srt
```

It picks 20-55 second stretches that make sense on their own. For each one you get:
- a new opening line, scored,
- the on-screen text for the first 2 seconds,
- a loop point,
- a note on cropping to vertical.

Aim for 3 Shorts per long video. Each should send viewers to the full explainer.

### 8. After it's published: `/yt-retention` and `/yt-comment`

**Retention:** 48 hours to 7 days after publishing, export the retention chart. In YouTube Studio:
the video → Analytics → Engagement → audience retention chart → download icon → "Audience retention".

```text
/yt-retention Here's the retention CSV for video 3: C:\Users\Jagadeesan\Downloads\retention.csv.
Transcript: D:\Youtube\media\00003\captions.srt. Duration 14:10.
```

You get three numbers and one fix:
- **Opening loss:** viewers lost in the first 30 seconds. Under 25% is healthy; above that, fix The Spark.
- **Drop points:** sudden drops, with what the narrator was saying at that moment.
- **Middle slide:** a steady loss through the middle, which means pacing. The fix is cutting, not rewriting.

Feed the lesson back:
- add banned openings or pacing rules to `voice.md` and `config/niche.yaml`,
- after about 30 videos, run `python -m ytauto report` to adjust the scoring weights.

**Comments:** paste the comment section in the first few hours after publishing:
```text
/yt-comment Here are the comments on video 3: <paste>
```

Comments are sorted into questions, corrections, praise and bait. You get replies under 30 words
and one comment to pin. Repeated questions are your next video ideas: add them as ideas, and if a
correction is right, say so plainly.

### 9. Monthly check-up: `/yt-audit`

After about 10 uploads, then once a month:
```text
/yt-audit https://www.youtube.com/@SparkAndProof
```

It looks at:
- your last 10 titles as a set,
- thumbnails at feed size,
- the first 15 seconds of the 3 newest videos,
- how regularly you upload,
- retention.

It ends with **one** fix to make, 3 things to keep, and what not to change yet.

## Weekly routine

| When | Do this |
| --- | --- |
| Monday | `/yt-viral` (or `python -m ytauto ideas`), then approve 2-3 ideas. Then `/yt-plan` for the week. |
| Tuesday | Review scripts the pipeline flagged. Use `/yt-script` for better hooks where it scored low. |
| Wednesday | Final review: `/yt-package` to compare titles and thumbnails, `/yt-chapters` and `/yt-seo`, then approve the upload. |
| Thursday | `/yt-shorts` on the week's video. Post 3 Shorts across the week. |
| 48 h after each upload | `/yt-comment` on the new comments. |
| Friday | `/yt-retention` on last week's video. Write the one lesson into `voice.md`. |
| Monthly | `/yt-audit` and `python -m ytauto report`. |

## Limits to keep in mind

- **The skills assume a creator who appears on camera.** Ignore advice about "saying it out loud"
  or "your desk". `voice.md` already tells them the channel is faceless.
- **Scores are rough guides.** The hook scorer was tuned on 74 hooks and judges wording only. Treat
  the outlier "formula" the same way.
- **Nothing invents numbers.** If a skill asks you for a figure, give a real, sourced one or leave
  the line without it.
- **The voice file and the pipeline config must agree.** If you change the format, tone or banned
  topics, update both `C:\Users\Jagadeesan\.claude\youtube\voice.md` and `D:\Youtube\config\niche.yaml`.

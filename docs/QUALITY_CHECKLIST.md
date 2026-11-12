# Spark and Proof: video quality checklist

Every finished video is checked against this list before it reaches you for final approval
(checkpoint 3). The pipeline runs the checks itself (`ytauto/stages/review.py`), fixes what it can,
re-renders, and checks again, up to `review.max_rounds` times. A video is marked READY_FOR_REVIEW
only when every item passes; otherwise it is marked QA_FAILED with the failing items listed.
Each video's results are written to `media/<id>/checklist.md`.

How each item is checked: **auto** = measured in code, **vision** = Claude looks at frames of the
video, **judge** = the script judge's score.

## Story and script

| ID | Requirement | Check | From your feedback |
|---|---|---|---|
| S1 | "The Spark" opens the video in at most `format.hook_max_words` (40) words and asks a question the video answers | auto | Hook trimmed for video #1 |
| S2 | Told as a story: real stakes, open loops paid off later, every section ends on a hook into the next, short/long sentence rhythm. Script score at least `scoring.script_threshold` (70) | judge | "Suspenseful and curiosity-driven… make it difficult to stop watching" |
| S3 | "The Proof" closes the story with named sources; at least 3 sources listed; channel outro is the last line | auto | Channel format |

## Narration and delivery

| ID | Requirement | Check | From your feedback |
|---|---|---|---|
| N1 | The channel narrator (Kokoro, bm_george) voices every line | auto | Channel voice |
| N2 | Every line has a delivery mark, and the pace varies: at least 15% of lines slow or fast, at most 35% slow | auto | "Natural rhythm, dynamic pacing, expressive delivery" |
| N3 | Dramatic pauses: at least one planned pause of 0.8 s or more per 2 minutes, and at least 80% of them audible in the voice track | auto | "Well-placed pauses… building anticipation" |

## Audio

| ID | Requirement | Check | From your feedback |
|---|---|---|---|
| A1 | No muted stretches: the audio track is continuous for the whole video | auto | "In many parts audio is muted, e.g. 13–16 s" |
| A2 | No dead air longer than 1.5 s | auto | Same |
| A3 | Loudness -14 LUFS (±1) | auto | YouTube loudness target |

## Picture

| ID | Requirement | Check | From your feedback |
|---|---|---|---|
| P1 | 1920×1080; length within the channel's range (`niche.yaml` format: 10–18 min, target 14; intro and outro allowed for) and in sync with the voice | auto | Channel format |
| P2 | No burned-in subtitles; captions ship separately as captions.srt | auto + vision | "Remove the subtitle… the text on video" |
| P3 | Every shot shows what the narration is about (or a clear visual metaphor for it). A line with no footage of its own borrows footage from nearby lines of its section, the previous take, or general b-roll of the subject; at most 5% of shots may be such fallbacks that miss their line | vision | Off-topic clips (turtle, cathedral, lantern…) |
| P4 | No product cut-outs, white or transparent backgrounds, or glitched/striped pictures | auto + vision | Fire-truck smear, white-background pump, striped hand pump |
| P5 | No cartoons, illustrations, AI-looking art, posed models, unrelated animals or office scenes | vision | Cartoon engineer, pin-up model, jellyfish |
| P6 | No stock clip appears more than twice (a take that simply runs on doesn't count) | auto | Same valve clip four times |
| P7 | No stock photos. Graphics and held frames move smoothly: one continuous move per picture, no jitter, no zoom in-then-out | auto | "The picture looks bouncy" |
| P8 | At most 2% of shots are fallback title cards | auto | Cards reading out "Valve Cutaway Animation" |

## On-screen labels

| ID | Requirement | Check | From your feedback |
|---|---|---|---|
| L1 | Every label uses the new design: dark glass pill, icon tile, key word highlighted in yellow, yellow edge glow, fits the frame | auto | "Looks old design… like the reference file" |
| L2 | Labels slide/fade in and out and are readable and uncut in the finished video | auto + vision | "Add little animations" |

## Packaging

| ID | Requirement | Check | From your feedback |
|---|---|---|---|
| K1 | 5 title options, each at most 60 characters | auto | Channel format |
| K2 | Thumbnails: a photo of the subject (no stray captions), and no text that contradicts the video | auto + vision | "57 bar" stray label; "PIPES WOULD BURST" contradicts the script |
| K3 | Description at most 4,900 characters, chapters from 0:00, sources cut only at whole lines, a visuals credit | auto | Sources cut mid-link |
| K4 | 8–15 tags | auto | Channel format |

## Files

| ID | Requirement | Check | From your feedback |
|---|---|---|---|
| F1 | final.mp4, captions.srt and 3 thumbnails exist; render leftovers are deleted | auto | 2.4 GB of leftovers |

## Still yours (not automated)

- Checkpoint 1: pick the idea. Checkpoint 2: approve the script. Checkpoint 3: watch the video and approve.
- Uploads go up **private** with a scheduled publish time until the YouTube API audit passes.

## When the checks run

Before the render, on the planned shots: every item except A1, A2, A3, P1 and F1 (they need the finished file), the Virality Score, and the gates except the two about the finished file. A failure there stops the run before any render time is spent. An approved script is not rewritten automatically (`virality.auto_revise_rounds: 0`); it comes back to you. After the render, the full list runs again on the finished video.

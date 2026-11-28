# Spark and Proof: faceless YouTube pipeline

*Science, explained with evidence.* Every video opens with the Spark (a surprising question) and closes with the Proof (what the research shows).

Automates a narrated Education & Science explainer channel from research to scheduled upload, with three human checkpoints. Pillars: how it works, science breakthroughs, space and Earth, AI and the future (see `config/niche.yaml`).

```
ideas ──► [1 approve idea] ──► web research ──► brief ──► [approve brief] ──► script ─► score ─► improve loop ──► [2 approve script]
      ──► voice ─► captions ─► storyboard ─► visuals ─► render ─► QA ─► metadata + thumbnails
      ──► [3 approve video, pick title/thumbnail] ──► upload (private, scheduled) ──► analytics ──► report
```

Each video is a row in `db/videos.sqlite` moving through statuses. `python -m ytauto run` advances every video one stage, so it is safe to run on a schedule.

| Stage | Module | Uses |
| --- | --- | --- |
| Niche | `config/niche.yaml`, `ytauto/niche.py` | The single source of truth for the brand (Spark and Proof, @SparkAndProof, tagline, outro), positioning, audience, tone, pillars and their shares, the storytelling framework, format and narration pace, the sourcing policy and evidence levels, red lines, packaging and Shorts principles. Validated at start-up (a wrong name, shares not summing to 1.0, a hook longer than its seconds, an unknown evidence level all stop the program); older niche files load through `niche.normalize`. Market research (RPM) is stored as unverified context and is never a scoring input |
| Ideas | `ytauto/stages/ideas.py`, `topics.py` | YouTube Data API searches rotated across the four pillars and the discovery categories (scientific, engineering, curiosity, emerging technology), keeping recent videos that beat their channel's subscriber count; Claude proposes ideas, each with a central question, a story and exactly one primary pillar (tie-break rules in `niche.yaml`). Ideas that cross the editorial red lines or repeat an earlier video are dropped. Each idea gets a topic-selection score (8 weighted criteria, each with reason and evidence); weak research means needs_research, never recommended. Pillars under their target share among the last 30 published videos get a small, capped bonus |
| Brief | `ytauto/stages/brief.py` | One Claude call after the idea is approved: every claim with its source and a status (supported, uncertain, needs a human), 3 concepts and at least 3 hooks scored, and an outline of beats. Saved as `media/<id>/brief.md` and `brief.json`; the video waits at BRIEF_READY until `python -m ytauto approve <id>` |
| Script | `ytauto/stages/script.py` | Claude (`claude-opus-5-5`, effort high), structured output, written from the approved brief and the measured lessons of earlier videos |
| Score + improve | `ytauto/stages/scorer.py` | Two separate scores: **script quality** (the 8-criterion rubric in `config/scoring_rubric.yaml`, judged by Claude in `scoring.judge_runs` independent runs, averaged, with a tie-break run when they disagree) and **topic potential** (from research data only, shown but never counted). Code checks are split into mandatory rules (structure, narration, visual notes, outro, sources: always block) and editorial rules in `scoring.rules` (block only if listed in `scoring.blocking_rules`). Every claim in the narration, on-screen text, title and thumbnail is mapped to evidence (VERIFIED, PARTIALLY_VERIFIED, UNSUPPORTED, CONTRADICTED, NEEDS_HUMAN_REVIEW); each 15-30 s segment is scored on ten retention signals; the title and thumbnail are reviewed together. An AI check that fails is retried, then sends the script to you: it never counts as a pass. Rewrites follow a priority order (structure, facts, hook, story, curiosity ...), touch only the sections named, and are kept only if they are safe and better. `scorer.approval()` is the one rule for SCRIPT_READY. Report: `media/<id>/script_review.md`; log: `media/<id>/_review/script_log.jsonl` |
| Voice | `ytauto/stages/voice.py` | Kokoro by default (local, voice `bm_george`), one synthesis per line with measured timings; ElevenLabs optional (`voice.provider`) |
| Captions | `ytauto/stages/captions.py` | SRT from word timings; chapters from section starts |
| Visuals | `ytauto/stages/assets.py` | Each line uses the first that exists: an explainer graphic, the line's AI clip (`media/<id>/ai_clips/line_NNN.mp4`), a relevant Pixabay video reviewed by Claude. A line with none stops the run, with Flow prompts in `ai_clips/NEEDED.md`; `approve` resumes it. No stock photos, and no NASA or Commons (`assets.prefer: video_only`, `assets.extra_sources: []`). On-screen labels (glass pill, Material icon, highlighted word) are drawn with Pillow |
| Render | `ytauto/stages/render.py` | ffmpeg: a shot every 5 seconds or less, optional 3D motion on stills, off by default (`render.parallax`; a local depth model, Depth Anything V2 Small, in `models/depth/`: download it from huggingface.co/onnx-community/depth-anything-v2-small, file onnx/model.onnx, saved as depth_anything_v2_small.onnx), labels that slide and fade in, music ducked under the voice, loudness at -14 LUFS (captions ship as captions.srt, not burned in) |
| Intro and Short | `ytauto/stages/intro.py`, `shorts.py` | The channel intro plays after the Spark: `assets/intro.mp4`, used as it is with its own sound (since 2026-11-28 a 4.5-second logo animation made in Google Flow, with the channel name and tagline added, at 1920x1080 30 fps and the narration's loudness, about -23 LUFS; rebuild it from a new Flow clip with `branding/make_intro.py`). If the file is missing, a 4-second title card is built (over `assets/intro_flow.mp4` if that exists). After the checks pass, a vertical Short under 60 s is cut from the video and uploads with it. Hashtags come from the most-viewed recent long videos and Shorts on the topic |
| QA | `ytauto/stages/qa.py` | Resolution, audio, audio continuity, duration, loudness, dead air, captions |
| Quality checklist | `ytauto/stages/review.py` | Every item of [docs/QUALITY_CHECKLIST.md](docs/QUALITY_CHECKLIST.md): Claude reviews every shot and the render, rejected footage is swapped out and the video re-rendered (up to `review.max_rounds`); results in `media/<id>/checklist.md` |
| Virality score and gates | `ytauto/stages/virality.py`, `evidence.py`, `licensing.py`, `ytauto/publishing.py` | [docs/VIRALITY_CHECKLIST.md](docs/VIRALITY_CHECKLIST.md) is the source of truth and is validated before every evaluation: every category, item and gate has a stable ID, and a gate without a check in code (or the reverse) is an error. Claude grades every item in `virality.judge_runs` validated runs (majority verdict, a tie is a fail; N/A only where the checklist allows it) against evidence measured from final.mp4: sampled frames (opening and ending separately), loudness, true peak, silences, black and frozen frames, and the speech compared with the script and captions. The speech check uses faster-whisper (in requirements.txt; the base.en model downloads on first use); without it, narration is reported as not verified and the technical gate waits for you. Eight gates (facts, licences, honest packaging, disclosure, inspection, technical, settings, your approval) each return PASS, FAIL, NEEDS_HUMAN_REVIEW, PENDING or ERROR; `publishing.decide()` turns them into APPROVED, BLOCKED, NEEDS_HUMAN_REVIEW, NOT_SCORED or EVALUATION_ERROR, and a high score never overrides a gate. Licences come from what was recorded at download (`_review/assets.json`) and, for music, one entry per track in `assets/music/licenses.json`. Report: `media/<id>/virality.md` |
| Metadata | `ytauto/stages/metadata.py` | 5 titles, description with chapters, sources and stock credits, tags, 3 thumbnails on a stock photo of the subject |
| Titles | `ytauto/stages/title_plan.py` | Its own stage, apart from script scoring: 20 titles from the whole script in six strategies (`niche.yaml` packaging.title.mix), each scored on 7 weighted criteria with its weakness, a better version and the lines that back it. Code rejects misleading, over-long, shouting, dated, banned-phrase or off-brand titles and near-copies of what already ranks (real YouTube search results; no search volume exists in the API). The top five become the title options; three title + thumbnail pairs go to Test & Compare. Report: `media/<id>/title_plan.md` |
| Thumbnails | `ytauto/stages/thumbnail_plan.py` | Five different concepts planned from the whole script (mystery, unexpected, scale, hidden world, consequence), scored on 8 weighted criteria, with image and negative prompts. Misleading, wordy or title-repeating concepts are rejected. Save an image made from a concept's prompt as `thumb_concept_<n>.jpg` to use it. Report: `media/<id>/thumbnail_plan.md` |
| Upload | `ytauto/stages/upload.py` | Private upload with `publishAt`, AI disclosure flag, thumbnail, captions. The upload checks the publishing decision itself and refuses unless it is APPROVED: your approval (`approve <id>` at the final review, or the Telegram button) records a fingerprint of the render, captions, chosen title and thumbnail, description, tags and settings, and any change afterwards voids it |
| Analytics | `ytauto/stages/analytics.py` | Snapshots at 6 h, 24 h, 48 h, 7 and 28 days (views, watch time, retention curve, shares, subscribers, CTR where the API offers it); `media/<id>/performance.md` against the checklist's targets, with the steepest drop-offs mapped to the narration; lessons added to docs/LESSONS.md at 7 and 28 days |

## Try it offline first

Dry run makes no paid calls. It uses canned Claude output, a placeholder tone instead of a voice, title cards instead of photos, and writes `upload_plan.json` instead of uploading.

```bash
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env          # DRY_RUN=1 is the default
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m ytauto ideas
.venv\Scripts\python -m ytauto approve 1
.venv\Scripts\python -m ytauto run
```

You need ffmpeg on your PATH.

## Going live

1. **Claude.** Choose one provider in `config/settings.yaml` → `llm.provider`.

    **`claude_code` (default): use your Claude Pro plan, no API bill.** The pipeline calls the Claude Code CLI in print mode, with no tools and JSON-schema output. Set it up once:
    1. Install the CLI from Windows PowerShell: `irm https://claude.ai/install.ps1 | iex`. This puts `claude` in `%USERPROFILE%\.local\bin`.
    2. Run `claude` once, type `/login`, and choose **Claude account (Pro/Max)**. Don't choose an API key.
    3. Leave `ANTHROPIC_API_KEY` empty in `.env`.

    Each video takes roughly 10–14 calls. That's fine for 1–2 videos a day. If Pro's usage limit is hit, the step fails with a clear message and is retried on the next `run`.

    If you don't install the CLI, the copy bundled with the Claude desktop app is found automatically. It still needs its own `/login`, and its path changes with every app update.

    **`api`: the Claude API, billed per use.** Set `ANTHROPIC_API_KEY` in `.env`, or run `ant auth login`. Requests use the server-side refusal fallback (`fallbacks: "default"`).
2. **YouTube research:** create an API key in Google Cloud with the YouTube Data API v3 enabled, and set `YOUTUBE_API_KEY`. The default 10 searches use 1,000 of the 10,000 daily quota units.
3. **YouTube upload and analytics:**
    - In the same Google Cloud project, enable the YouTube Data API v3 and the YouTube Analytics API.
    - Create an OAuth client of type "Desktop app" and save its JSON as `config/client_secret.json`.
    - Run `python -m ytauto auth-youtube` once and sign in as the channel owner.
    - Uploads from an unaudited API project stay private. To publish or schedule public videos through the API, apply for YouTube's API compliance audit. Until it passes, set videos to public in YouTube Studio yourself.
    - Custom thumbnails need a phone-verified channel.
4. **Voice.** Set `voice.provider` in `config/settings.yaml`. Use one voice consistently: it becomes the channel's identity.

    **`kokoro` (default): free, runs on your PC, commercial use allowed (Apache 2.0).**
    - Needs `pip install kokoro-onnx` (in `requirements.txt`) and two model files in `models/kokoro/`: [kokoro-v1.0.onnx](https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx) (325 MB) and [voices-v1.0.bin](https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin) (28 MB).
    - Pick the voice with `kokoro_voice`. There are samples in `branding/voice_samples/`; English voices start with `am_`/`af_` (American) or `bm_`/`bf_` (British).
    - It runs at about 2× real time on a CPU, so a 14-minute narration takes about 7 minutes.

    **`elevenlabs`: paid, more expressive.** Set `ELEVENLABS_API_KEY` and `ELEVENLABS_VOICE_ID`. The free plan doesn't allow commercial use.
5. **Visuals:** set `PIXABAY_API_KEY` (free: sign up at pixabay.com, then open pixabay.com/api/docs). Pexels also works (`assets.provider: pexels`), but it paused new keys in Oct 2026. Stock clips only, never photos, by default (`assets.prefer: video_only`; downloads are cached in `media/_stock`), and credits are added to the description automatically.
6. **Music (optional):** put licensed tracks in `assets/music/`. The YouTube Audio Library is free.
7. **Approvals on your phone (optional):** create a bot with @BotFather and set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`. Each checkpoint then sends Approve / Reject buttons.
8. Set `DRY_RUN=0`.

## Daily use

```bash
python -m ytauto ideas                      # propose ideas (run daily)
python -m ytauto status                     # everything and where it stands
python -m ytauto show 7                     # script, score card, QA, history
python -m ytauto approve 7                  # pass the current checkpoint
python -m ytauto approve 7 --title 2 --thumb 3   # at final review: choose title and thumbnail
python -m ytauto reject 7 --note "too similar to #4"
python -m ytauto retry 7                    # re-render after QA_FAILED
python -m ytauto run                        # advance everything (schedule every 30 min)
python -m ytauto report                     # weekly: performance and rubric calibration
```

To schedule it on Windows, the Windows scheduled task `ytauto-daily` runs `daily_run.bat` (in the repo root) every day
at 11:00 (IST). A run missed while the PC was off starts as soon as it's back on. The batch file changes to the repo folder
and appends everything the run prints to `db\run_log.txt`. A daily run is what saves the analytics snapshots on time
(6 h, 24 h, 48 h, 7 days, 28 days after publishing). It never skips a checkpoint: anything waiting for your `approve`
stays waiting. To create the task again (PowerShell):

```powershell
Register-ScheduledTask -TaskName ytauto-daily -Action (New-ScheduledTaskAction -Execute "D:\Youtube_v2\daily_run.bat" -WorkingDirectory "D:\Youtube_v2") -Trigger (New-ScheduledTaskTrigger -Daily -At 11:00) -Settings (New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew)
```

Remove it with `Unregister-ScheduledTask -TaskName ytauto-daily`. Claude steps in a scheduled run use the Claude Code
CLI's own sign-in (`claude auth login`), not the desktop app's.

## Tuning

- `config/niche.yaml`: positioning, the four pillars and their shares, tone, length, banned topics.
- `config/scoring_rubric.yaml`: criteria and weights. After about 30 published videos, run `report`. Lower the weight of any criterion whose correlation with average view percentage stays near zero.
- `config/settings.yaml`: models, effort, score threshold, attempt cap, render settings, upload defaults. `contains_synthetic_media` stays `true` whenever realistic AI visuals are used.

## Statuses

`IDEA_PROPOSED` → `IDEA_APPROVED` → `BRIEF_READY` → `BRIEF_APPROVED` → `SCRIPT_READY` (or `SCRIPT_NEEDS_REVIEW` / `EVALUATION_FAILED`) → `SCRIPT_APPROVED` (or `CLIPS_NEEDED` while Flow clips are missing) → `READY_FOR_REVIEW` (or `QA_FAILED`) → `FINAL_APPROVED` → `SCHEDULED` (uploaded, private until its publish time) → `PUBLISHED` (YouTube shows it public; set by the next `run`). `REJECTED` can happen at any checkpoint. `NEEDS_HUMAN` remains only for videos from before 2026-11-11. What to do at each stopped status: [WORKFLOW.md](WORKFLOW.md); the full list is `ytauto/db.py` `Status`.

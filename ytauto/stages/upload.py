"""Stage 7: upload as private with a scheduled publish time, then thumbnail and captions."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import publishing
from ..config import Config


def _guard(cfg: Config, video: dict) -> dict:
    """The publishing decision, checked here so nothing can upload around it. A dry run uploads nothing, so there the
    decision is recorded in the plan instead of enforced."""
    if cfg.dry_run:
        return publishing.current_decision(cfg, video)
    return publishing.require_publishable(cfg, video)


def next_publish_time(cfg: Config) -> str:
    hour = cfg.settings["upload"]["publish_hour_utc"]
    t = datetime.now(timezone.utc).replace(hour=hour, minute=0, second=0, microsecond=0)
    if t <= datetime.now(timezone.utc) + timedelta(hours=2):
        t += timedelta(days=1)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def upload(cfg: Config, video: dict, video_dir: Path, record=None) -> tuple[str, str]:
    """Uploads the chosen title and thumbnail, only if publishing.current_decision is APPROVED (raises
    PublishBlocked otherwise). Returns (youtube_video_id, publish_at). Dry run writes upload_plan.json instead.

    Three steps: the video, its thumbnail, its captions. `record(**fields)` is called after each one succeeds (the
    pipeline saves it at once), and a step already recorded in metadata["upload"] is skipped, so a run that fails
    after the video is up finishes the missing steps next time instead of uploading the video again."""
    decision = _guard(cfg, video)
    record = record or (lambda **_: None)
    done = dict((video.get("metadata") or {}).get("upload") or {})
    u = cfg.settings["upload"]
    meta = video["metadata"]
    title, thumbnail, problems = publishing.chosen(meta)
    if problems and not cfg.dry_run:
        raise publishing.PublishBlocked({"status": publishing.BLOCKED, "reasons": problems})
    publish_at = done.get("publish_at") or video.get("publish_at") or next_publish_time(cfg)
    body = {
        "snippet": {"title": title, "description": meta["description"], "tags": meta["tags"],
                    "categoryId": u["category_id"], "defaultLanguage": cfg.niche["language"],
                    "defaultAudioLanguage": cfg.niche["language"]},
        "status": {
            # A scheduled publish requires privacyStatus "private" plus publishAt.
            "privacyStatus": u["privacy"],
            "publishAt": publish_at,
            "selfDeclaredMadeForKids": bool(u.get("made_for_kids", False)),
            # YouTube's altered/synthetic content disclosure for realistic AI-generated material.
            "containsSyntheticMedia": u["contains_synthetic_media"],
        },
    }
    if cfg.dry_run:
        (video_dir / "upload_plan.json").write_text(json.dumps({"body": body, "thumbnail": thumbnail, "decision": decision}, indent=2), encoding="utf-8")
        return f"dryrun-{video['id']}", publish_at

    from googleapiclient.http import MediaFileUpload
    from ..youtube_auth import youtube

    yt = youtube()
    vid = done.get("video_id") or video.get("youtube_id")
    if not vid:
        request = yt.videos().insert(part="snippet,status", body=body,
                                     media_body=MediaFileUpload(str(video_dir / "final.mp4"), chunksize=-1, resumable=True))
        response = None
        while response is None:
            _, response = request.next_chunk()
        vid = response["id"]
        record(video_id=vid, publish_at=publish_at)   # saved before anything else can fail
    if not done.get("thumbnail"):
        yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(video_dir / thumbnail))).execute()
        record(thumbnail=True)
    if not done.get("captions"):
        yt.captions().insert(part="snippet",
                             body={"snippet": {"videoId": vid, "language": cfg.niche["language"], "name": "English"}},
                             media_body=MediaFileUpload(str(video_dir / "captions.srt"))).execute()
        record(captions=True)
    return vid, publish_at


def upload_short(cfg: Config, short: dict, video_dir: Path, full_video_id: str, publish_at: str, video: dict) -> str:
    """The Short, private and scheduled with the full video, pointing viewers to it. Returns its id. Checks the full
    video's publishing decision itself (the Short is part of what you approved)."""
    _guard(cfg, video)
    u = cfg.settings["upload"]
    tags = " ".join(f"#{h}" for h in short["hashtags"])
    body = {"snippet": {"title": short["title"], "description": f"Full video: https://youtu.be/{full_video_id}\n\n{tags}",
                        "tags": short["hashtags"], "categoryId": u["category_id"], "defaultLanguage": cfg.niche["language"],
                        "defaultAudioLanguage": cfg.niche["language"]},
            "status": {"privacyStatus": u["privacy"], "publishAt": publish_at, "selfDeclaredMadeForKids": bool(u.get("made_for_kids", False)),
                       "containsSyntheticMedia": u["contains_synthetic_media"]}}
    if cfg.dry_run:
        (video_dir / "upload_plan_short.json").write_text(json.dumps(body, indent=2), encoding="utf-8")
        return f"dryrun-short-{full_video_id}"
    from googleapiclient.http import MediaFileUpload
    from ..youtube_auth import youtube

    request = youtube().videos().insert(part="snippet,status", body=body, media_body=MediaFileUpload(
        str(video_dir / short["file"]), chunksize=-1, resumable=True))
    response = None
    while response is None:
        _, response = request.next_chunk()
    return response["id"]

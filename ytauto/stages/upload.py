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


WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _when(stamp: str) -> datetime:
    return datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))


def next_publish_time(cfg: Config, taken: list[str] = (), now: datetime | None = None) -> str:
    """The next publishing slot: publish_hour_utc, at least 2 hours ahead, at least upload.min_days_between days after
    the latest video already scheduled or published (`taken`), on upload.publish_weekday when one is set. A steady
    weekly slot lets YouTube and viewers learn when the channel posts."""
    u = cfg.settings["upload"]
    now = now or datetime.now(timezone.utc)
    t = now.replace(hour=u["publish_hour_utc"], minute=0, second=0, microsecond=0)
    if t <= now + timedelta(hours=2):
        t += timedelta(days=1)
    if (gap := u.get("min_days_between") or 0) and (times := [_when(x) for x in taken if x]):
        t = max(t, (max(times) + timedelta(days=gap)).replace(hour=t.hour, minute=0, second=0, microsecond=0))
    if day := (u.get("publish_weekday") or "").lower():
        while WEEKDAYS[t.weekday()] != day:
            t += timedelta(days=1)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def short_publish_time(cfg: Config, publish_at: str) -> str:
    """The Short goes out upload.short_delay_days after its video, so the channel has something new between main
    videos (0 = with the video)."""
    days = cfg.settings["upload"].get("short_delay_days") or 0
    return (_when(publish_at) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def playlist_for(cfg: Config, yt, pillar: str) -> str:
    """The channel's playlist for a pillar, titled with the pillar's label ("How It Works"): the remembered one, else
    one of the channel's playlists with that title, else a new public one. Remembered in youtube_playlists.json
    beside the database ({pillar: playlist id})."""
    store = cfg.db_path.parent / "youtube_playlists.json"
    known = json.loads(store.read_text(encoding="utf-8")) if store.exists() else {}
    if known.get(pillar):
        return known[pillar]
    label = cfg.niche["pillars"][pillar]["label"]
    found = yt.playlists().list(part="snippet", mine=True, maxResults=50).execute()
    pid = next((p["id"] for p in found.get("items", []) if p["snippet"]["title"].strip().lower() == label.lower()), None)
    if not pid:
        n = cfg.niche
        pid = yt.playlists().insert(part="snippet,status", body={
            "snippet": {"title": label, "description": f"{label}: {n['channel_name']} ({n['channel_handle']}). {n['tagline']}",
                        "defaultLanguage": n["language"]},
            "status": {"privacyStatus": "public"}}).execute()["id"]
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text(json.dumps(known | {pillar: pid}, indent=1), encoding="utf-8")
    return pid


def add_to_playlist(cfg: Config, yt, video: dict, youtube_id: str) -> str | None:
    """Adds the video to its pillar's playlist (upload.playlists), so one video leads to the next. Returns the playlist
    id, or None when playlists are off or the video has no known pillar."""
    pillar = video.get("pillar")
    if not cfg.settings["upload"].get("playlists") or pillar not in (cfg.niche.get("pillars") or {}):
        return None
    pid = playlist_for(cfg, yt, pillar)
    yt.playlistItems().insert(part="snippet", body={"snippet": {
        "playlistId": pid, "resourceId": {"kind": "youtube#video", "videoId": youtube_id}}}).execute()
    return pid


def upload(cfg: Config, video: dict, video_dir: Path, record=None, taken: list[str] = ()) -> tuple[str, str]:
    """Uploads the chosen title and thumbnail, only if publishing.current_decision is APPROVED (raises
    PublishBlocked otherwise). Returns (youtube_video_id, publish_at). Dry run writes upload_plan.json instead.

    Three steps: the video, its thumbnail, its captions. `record(**fields)` is called after each one succeeds (the
    pipeline saves it at once), and a step already recorded in metadata["upload"] is skipped, so a run that fails
    after the video is up finishes the missing steps next time instead of uploading the video again. A fourth step adds
    it to its pillar's playlist (upload.playlists). `taken`: other videos' publish times, for the weekly slot."""
    decision = _guard(cfg, video)
    record = record or (lambda **_: None)
    done = dict((video.get("metadata") or {}).get("upload") or {})
    u = cfg.settings["upload"]
    meta = video["metadata"]
    title, thumbnail, problems = publishing.chosen(meta)
    if problems and not cfg.dry_run:
        raise publishing.PublishBlocked({"status": publishing.BLOCKED, "reasons": problems})
    publish_at = done.get("publish_at") or video.get("publish_at") or next_publish_time(cfg, taken)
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
        pillar = (cfg.niche.get("pillars") or {}).get(video.get("pillar") or "") or {}
        (video_dir / "upload_plan.json").write_text(json.dumps({"body": body, "thumbnail": thumbnail, "decision": decision,
                                                                "playlist": pillar.get("label") if u.get("playlists") else None},
                                                               indent=2), encoding="utf-8")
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
    if not done.get("playlist") and (pid := add_to_playlist(cfg, yt, video, vid)):
        record(playlist=pid)
    return vid, publish_at


def upload_short(cfg: Config, short: dict, video_dir: Path, full_video_id: str, publish_at: str, video: dict) -> str:
    """The Short, private and scheduled upload.short_delay_days after the full video (short_publish_time), pointing
    viewers to it. Returns its id. Checks the full video's publishing decision itself (the Short is part of what you
    approved)."""
    _guard(cfg, video)
    u = cfg.settings["upload"]
    publish_at = short_publish_time(cfg, publish_at)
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

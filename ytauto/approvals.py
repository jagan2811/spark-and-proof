"""Human checkpoints. Telegram buttons when configured; the CLI (`approve` / `reject`) always works."""
from __future__ import annotations

import requests

from pathlib import Path

from .config import Config, env, get_config
from .db import DB, Status


def offset_file(db: DB) -> Path:
    """Which Telegram updates were already applied: beside the database it belongs to (db/ in production, a temp
    folder in tests), so a test or a second database can never move the real one's offset."""
    return Path(db.path).parent / "telegram_offset.txt"


def _telegram(method: str, **payload) -> dict | None:
    token = env("TELEGRAM_BOT_TOKEN")
    if not token or not env("TELEGRAM_CHAT_ID"):
        return None
    r = requests.post(f"https://api.telegram.org/bot{token}/{method}", json=payload, timeout=30)
    r.raise_for_status()
    return r.json()


def notify(video: dict, text: str) -> None:
    """Send a checkpoint message with Approve / Reject buttons (no-op without Telegram config)."""
    _telegram("sendMessage", chat_id=env("TELEGRAM_CHAT_ID"), text=text[:4000],
              reply_markup={"inline_keyboard": [[
                  {"text": "Approve", "callback_data": f"a:{video['id']}"},
                  {"text": "Reject", "callback_data": f"r:{video['id']}"},
              ]]})


def try_notify(video: dict, text: str) -> str:
    """`notify`, for callers whose own work already succeeded: the message is a convenience (the CLI `status` shows
    the same thing), so a Telegram outage is reported, not raised. Returns why it failed, or ""."""
    try:
        notify(video, text)
        return ""
    except Exception as e:   # any failure of the optional messaging channel; the caller logs the reason
        return f"Telegram message for #{video.get('id')} not sent ({type(e).__name__}: {str(e)[:200]})"


def approve(db: DB, video_id: int, note: str = "", cfg: Config | None = None, accept_unsourced: bool = False,
            accept_unevaluated: bool = False) -> str:
    """A human's approval of the current checkpoint (CLI or the configured Telegram chat; nothing else calls this).
    At the final review it records who approved which exact render and packaging, and is refused unless every other
    publishing gate passed on that render."""
    v = db.get(video_id)
    if not v:
        raise ValueError(f"No video {video_id}")
    nxt = Status.APPROVALS.get(v["status"])
    if v["status"] == Status.EVALUATION_FAILED:
        # Nothing was scored, so there is nothing to approve: evaluate again, or say explicitly that you accept it.
        if not accept_unevaluated:
            raise ValueError(f"Video {video_id}: the script's evaluation failed, so it has no score to approve. Evaluate it "
                             f"again with: python -m ytauto improve {video_id}  (or accept it unscored with: "
                             f"python -m ytauto approve {video_id} --accept-unevaluated)")
        nxt, note = Status.SCRIPT_APPROVED, f"{note or 'approved'}: script accepted without a completed evaluation"
    if not nxt:
        raise ValueError(f"Video {video_id} is {v['status']}: nothing to approve at this stage")
    if v["status"] == Status.BRIEF_READY:
        from .stages import brief as brief_stage
        plan = brief_stage.load((cfg or get_config()).video_dir(video_id))
        loose = brief_stage.unlinked(plan) if plan else []
        if loose and not accept_unsourced:
            raise ValueError(f"Brief {video_id} has {len(loose)} claim(s) with no URL or DOI (claims {loose[:12]}): add the links "
                             f"in brief.json, or accept them as they are with: python -m ytauto approve {video_id} --accept-unsourced")
        if loose:
            note = f"{note or 'approved'}: {len(loose)} claim(s) accepted without a URL or DOI"
    if v["status"] == Status.READY_FOR_REVIEW:
        from . import publishing
        record = publishing.record_approval(cfg or get_config(), v, note or "cli")
        db.update(video_id, metadata=(v.get("metadata") or {}) | {"approval": record})
        note = f"{note or 'approved'}: render {record['render_id']}, title \"{record['title']}\""
    db.set_status(video_id, nxt, note or "approved")
    return nxt


def reject(db: DB, video_id: int, note: str = "") -> None:
    db.set_status(video_id, Status.REJECTED, note or "rejected")


def poll(db: DB) -> int:
    """Apply button presses since the last poll. Returns how many were applied."""
    offsets = offset_file(db)
    offset = int(offsets.read_text()) if offsets.exists() else 0
    res = _telegram("getUpdates", offset=offset, timeout=0, allowed_updates=["callback_query"])
    if not res:
        return 0
    applied = 0
    offsets.parent.mkdir(parents=True, exist_ok=True)
    for update in res.get("result", []):
        q = update.get("callback_query")
        if q and str(q["message"]["chat"]["id"]) == env("TELEGRAM_CHAT_ID"):   # only the configured chat may approve
            action, vid = q["data"].split(":")
            try:
                if action == "a":
                    answer = f"Approved -> {approve(db, int(vid), 'telegram')}"
                else:
                    reject(db, int(vid), "telegram")
                    answer = "Rejected"
                applied += 1
            except ValueError as e:
                answer = str(e)
            try:
                _telegram("answerCallbackQuery", callback_query_id=q["id"], text=answer[:190])
            except Exception as e:   # the press is already applied; only the acknowledgement on the phone failed
                print(f"Telegram: couldn't acknowledge the press on #{vid} ({type(e).__name__}: {str(e)[:200]})")
        # Saved after each update, so one that fails later in the list can't make the earlier ones apply twice.
        offset = update["update_id"] + 1
        offsets.write_text(str(offset))
    return applied

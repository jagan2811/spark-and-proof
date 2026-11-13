"""The YouTube Data API's daily quota (10,000 units by default). When YouTube says it is used up, that is recorded
beside the database until the quota resets, and calls that spend it wait instead of failing: a used-up quota is not
a broken stage, so it never counts towards pausing a video (pipeline.max_stage_failures).

YouTube resets the quota at midnight Pacific time. This PC has no time-zone database (zoneinfo has no
America/Los_Angeles here), so the reset is taken as 08:00 UTC: midnight in winter, an hour after the summer reset.
Waiting an hour too long is harmless; retrying too early would only fail again."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

REASONS = ("quotaExceeded", "dailyLimitExceeded")
RESET_UTC_HOUR = 8


class QuotaExhausted(RuntimeError):
    """The YouTube Data API quota is used up until `until`."""

    def __init__(self, until: datetime):
        self.until = until
        super().__init__(f"YouTube API quota used up; it resets around {until:%Y-%m-%d %H:%M} UTC. "
                         "Calls that need it wait until then.")


def _state() -> Path:
    from .config import get_config
    return get_config().db_path.parent / "youtube_quota.json"


def is_quota_error(e: BaseException) -> bool:
    """A 403 whose body names a quota reason, from `requests` (e.response) or the Google client (e.resp, e.content)."""
    if isinstance(e, QuotaExhausted):
        return True
    response = getattr(e, "response", None)
    status = getattr(response, "status_code", None) or getattr(getattr(e, "resp", None), "status", None)
    body = getattr(response, "text", None) or getattr(e, "content", b"") or b""
    body = body.decode(errors="replace") if isinstance(body, bytes) else str(body)
    try:
        return int(status or 0) == 403 and any(r in body for r in REASONS)
    except (TypeError, ValueError):
        return False


def next_reset(now: datetime | None = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    reset = now.replace(hour=RESET_UTC_HOUR, minute=0, second=0, microsecond=0)
    return reset if reset > now else reset + timedelta(days=1)


def record(now: datetime | None = None) -> datetime:
    """YouTube said the quota is used up: remember it until the next reset. Returns that time."""
    until = next_reset(now)
    path = _state()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"until": until.isoformat(timespec="seconds")}), encoding="utf-8")
    return until


def blocked_until(now: datetime | None = None) -> datetime | None:
    """The reset time while the quota is known to be used up, else None."""
    path = _state()
    if not path.exists():
        return None
    try:
        until = datetime.fromisoformat(json.loads(path.read_text(encoding="utf-8"))["until"])
    except (ValueError, KeyError, TypeError):
        return None
    return until if until > (now or datetime.now(timezone.utc)) else None


def check() -> None:
    """Raises QuotaExhausted, without spending anything, while the quota is known to be used up."""
    if until := blocked_until():
        raise QuotaExhausted(until)


def exhausted() -> QuotaExhausted:
    """Records a used-up quota and returns the exception to raise."""
    return QuotaExhausted(record())

"""The publishing decision: one function decides whether a video may be uploaded, and the upload calls it itself.

Statuses: APPROVED, BLOCKED, NEEDS_HUMAN_REVIEW, NOT_SCORED, EVALUATION_ERROR. Only APPROVED uploads, and only when
- the stored Virality evaluation is complete (scored on the render, no evaluation error),
- every mandatory gate passed on the render that is on disk now (same render id), with the checklist unchanged,
- a human approved this exact content: approval is recorded by `record_approval` (the CLI `approve` or the
  Telegram button, never an LLM) with a fingerprint of the render, captions, chosen title and thumbnail,
  description, tags and upload settings. Any change afterwards makes the approval stale.
A high Virality Score never overrides any of this.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from .config import Config

APPROVED, BLOCKED, NEEDS_HUMAN_REVIEW, NOT_SCORED, EVALUATION_ERROR = (
    "APPROVED", "BLOCKED", "NEEDS_HUMAN_REVIEW", "NOT_SCORED", "EVALUATION_ERROR")
HUMAN_GATE = "human_approval"


class PublishBlocked(RuntimeError):
    def __init__(self, decision: dict):
        self.decision = decision
        super().__init__(f"Upload blocked ({decision['status']}): " + "; ".join(decision["reasons"][:5]))


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def render_id(d: Path) -> str | None:
    """Identifies the render on disk: a hash of final.mp4. None when there is no render."""
    final = d / "final.mp4"
    return _sha(final)[:16] if final.exists() else None


def mark_render(d: Path, status: str, script_sha: str) -> None:
    """Written by the pipeline around every render: "rendering" before it starts, "done" once final.mp4 is written.
    So a render that died halfway can't leave an older final.mp4 looking like the result of the latest run."""
    (d / "_review").mkdir(parents=True, exist_ok=True)
    (d / "_review" / "render.json").write_text(json.dumps(
        {"status": status, "script_sha": script_sha, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}), encoding="utf-8")


def render_problem(d: Path, video: dict) -> str:
    """Why final.mp4 can't be published as this video's render, or "". No record at all means a render made before
    records existed, which is accepted as it was."""
    f = d / "_review" / "render.json"
    if not f.exists():
        return ""
    try:
        r = json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        return "the render record is unreadable: render again"
    if r.get("status") != "done":
        return "the last render did not finish, so final.mp4 is from an earlier run: render again"
    if video.get("script"):
        from .schemas import Script
        from .stages.script import voice_hash
        if r.get("script_sha") != voice_hash(Script.model_validate(video["script"])):
            return "final.mp4 was rendered from a different version of the script: render again"
    return ""


def chosen(meta: dict) -> tuple[str | None, str | None, list[str]]:
    """The chosen title and thumbnail file, with problems if an index is invalid or the file is missing."""
    problems = []
    titles, thumbs = meta.get("titles") or [], meta.get("thumbnails") or []
    ti, hi = meta.get("chosen_title", 0), meta.get("chosen_thumbnail", 0)
    title = titles[ti] if isinstance(ti, int) and 0 <= ti < len(titles) else None
    thumb = thumbs[hi] if isinstance(hi, int) and 0 <= hi < len(thumbs) else None
    if title is None:
        problems.append(f"chosen title {ti!r} is not one of the {len(titles)} titles")
    if thumb is None:
        problems.append(f"chosen thumbnail {hi!r} is not one of the {len(thumbs)} thumbnails")
    return title, thumb, problems


def fingerprint(cfg: Config, video: dict, d: Path) -> str:
    """Everything a human approves: the render, captions, chosen title and thumbnail, description, tags, the Short,
    and the upload settings. Changing any of them changes this."""
    meta = video.get("metadata") or {}
    title, thumb, _ = chosen(meta)
    u = cfg.settings.get("upload") or {}
    parts = {"video_id": video["id"], "render": render_id(d), "title": title,
             "thumbnail": _sha(d / thumb) if thumb and (d / thumb).exists() else None,
             "captions": _sha(d / "captions.srt") if (d / "captions.srt").exists() else None,
             "description": meta.get("description"), "tags": meta.get("tags"),
             "short": _sha(d / meta["short"]["file"]) if (meta.get("short") or {}).get("file") and (d / meta["short"]["file"]).exists() else None,
             "settings": {k: u.get(k) for k in ("privacy", "contains_synthetic_media", "made_for_kids", "category_id")}}
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def approval_gate(cfg: Config, video: dict, d: Path) -> dict:
    """The human approval gate, checked live: PASS for a valid approval of this exact content, PENDING without one,
    FAIL when the approval is for another video or for content that has since changed."""
    a = (video.get("metadata") or {}).get("approval")
    if not a:
        return {"status": "PENDING", "evidence": "no approval recorded", "action": f"approve: python -m ytauto approve {video['id']}"}
    if a.get("video_id") != video["id"]:
        return {"status": "FAIL", "evidence": f"the approval recorded is for video {a.get('video_id')}", "action": "approve this video"}
    if a.get("fingerprint") != fingerprint(cfg, video, d):
        return {"status": "FAIL", "evidence": f"approved {a.get('approved_at')} by {a.get('by')}, but the video, captions, "
                "title, thumbnail, description, tags or settings changed since", "action": "review the new version and approve again"}
    return {"status": "PASS", "evidence": f"approved {a['approved_at']} by {a['by']} (render {a.get('render_id')})", "action": ""}


def decide(vir: dict | None, gates: list[dict] | None, *, ignore_approval: bool = False) -> dict:
    """The one publishing rule. With `ignore_approval`, answers "is it ready for a human to approve?"."""
    reasons: list[str] = []
    if not vir or not gates or "status" not in vir:
        return {"status": NOT_SCORED, "reasons": ["no complete Virality evaluation on record: run python -m ytauto virality <id>"]}
    if vir["status"] == EVALUATION_ERROR or any(g.get("status") == "ERROR" for g in gates):
        reasons += [f"evaluation error: {e}" for e in vir.get("errors", [])[:5]]
        reasons += [f"gate {g['id']}: {g.get('evidence', '')}" for g in gates if g.get("status") == "ERROR"]
        return {"status": EVALUATION_ERROR, "reasons": reasons or ["evaluation error"]}
    if not vir.get("rendered"):
        return {"status": NOT_SCORED, "reasons": ["only a preliminary evaluation before the render exists"]}
    failed = [g for g in gates if g.get("status") == "FAIL" and not (ignore_approval and g["id"] == HUMAN_GATE)]
    if failed:
        return {"status": BLOCKED, "reasons": [f"gate {g['id']} failed: {g.get('evidence', '')}" for g in failed]}
    review = [g for g in gates if g.get("status") in ("NEEDS_HUMAN_REVIEW", "PENDING") and not (ignore_approval and g["id"] == HUMAN_GATE)]
    review_reasons = [f"gate {g['id']}: {g.get('evidence', '')}" for g in review]
    review_reasons += [f"judges disagree on critical item {i}" for i in vir.get("critical_disputes", [])]
    if review_reasons:
        return {"status": NEEDS_HUMAN_REVIEW, "reasons": review_reasons}
    if not all(g.get("status") == "PASS" or (ignore_approval and g["id"] == HUMAN_GATE) for g in gates):
        return {"status": BLOCKED, "reasons": ["a gate has an unknown status"]}
    return {"status": APPROVED, "reasons": []}


def current_decision(cfg: Config, video: dict) -> dict:
    """The decision for the video as it is on disk now: the stored evaluation must be for the current render and
    checklist, and the approval gate is re-checked live."""
    from .stages import virality
    d = cfg.video_dir(video["id"])
    stored = (video.get("metadata") or {}).get("virality")
    if not stored or "gates" not in stored or "status" not in stored:
        return decide(None, None)
    rid = render_id(d)
    if rid is None:
        return {"status": BLOCKED, "reasons": ["final.mp4 is missing"]}
    if problem := render_problem(d, video):
        return {"status": BLOCKED, "reasons": [problem]}
    if stored.get("render_id") != rid:
        return {"status": NOT_SCORED, "reasons": ["the evaluation is for a different render: rescore it"]}
    try:
        version = virality.load_checklist()["version"]
    except virality.ChecklistError as e:
        return {"status": EVALUATION_ERROR, "reasons": [str(e)]}
    if stored.get("checklist_version") != version:
        return {"status": NOT_SCORED, "reasons": ["the checklist changed since the evaluation: rescore it"]}
    gates = [g for g in stored["gates"] if g.get("id") != HUMAN_GATE]
    gates.append({"id": HUMAN_GATE, **approval_gate(cfg, video, d)})
    _, _, problems = chosen(video.get("metadata") or {})
    if problems:
        return {"status": BLOCKED, "reasons": problems}
    return decide(stored, gates)


def require_publishable(cfg: Config, video: dict) -> dict:
    """Raises PublishBlocked unless the current decision is APPROVED. Called by the upload functions themselves."""
    decision = current_decision(cfg, video)
    if decision["status"] != APPROVED:
        raise PublishBlocked(decision)
    return decision


def record_approval(cfg: Config, video: dict, by: str) -> dict:
    """Your approval at checkpoint 3. Refused unless every other gate passed on the current render; records who,
    when, which render and a fingerprint of the approved content."""
    d = cfg.video_dir(video["id"])
    stored = (video.get("metadata") or {}).get("virality") or {}
    rid = render_id(d)
    pre = decide(stored, stored.get("gates"), ignore_approval=True) if stored.get("render_id") == rid and rid else \
        {"status": NOT_SCORED, "reasons": ["the evaluation is not for the render on disk"]}
    _, _, problems = chosen(video.get("metadata") or {})
    if problem := render_problem(d, video):
        problems = problems + [problem]
    if pre["status"] != APPROVED or problems:
        if not cfg.dry_run:
            raise ValueError(f"Video {video['id']} can't be approved ({pre['status']}): " + "; ".join((pre["reasons"] + problems)[:4]))
    return {"video_id": video["id"], "approved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "by": by,
            "render_id": rid, "fingerprint": fingerprint(cfg, video, d),
            "title": chosen(video["metadata"])[0], "thumbnail": chosen(video["metadata"])[1]}

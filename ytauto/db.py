"""SQLite store: one row per video moving through the status state machine."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


class Status:
    IDEA_PROPOSED = "IDEA_PROPOSED"
    IDEA_APPROVED = "IDEA_APPROVED"          # checkpoint 1 passed
    BRIEF_READY = "BRIEF_READY"              # claims, concepts, hooks, outline: waiting for your approval
    BRIEF_APPROVED = "BRIEF_APPROVED"
    SCRIPT_READY = "SCRIPT_READY"            # scored, waiting for checkpoint 2
    SCRIPT_APPROVED = "SCRIPT_APPROVED"
    QA_FAILED = "QA_FAILED"
    READY_FOR_REVIEW = "READY_FOR_REVIEW"    # QA passed, waiting for checkpoint 3
    FINAL_APPROVED = "FINAL_APPROVED"
    SCHEDULED = "SCHEDULED"                  # uploaded private with publish_at
    PUBLISHED = "PUBLISHED"                  # YouTube shows it public (checked by analytics; set early if made public by hand)
    SCRIPT_NEEDS_REVIEW = "SCRIPT_NEEDS_REVIEW"   # the rewrite loop stopped below the bar: read script_review.md
    EVALUATION_FAILED = "EVALUATION_FAILED"       # a judge, fact check or audit could not finish: nothing was scored
    CLIPS_NEEDED = "CLIPS_NEEDED"                 # lines without usable footage: make them from ai_clips/NEEDED.md
    NEEDS_HUMAN = "NEEDS_HUMAN"              # the three above, before they were told apart (older videos only)
    REJECTED = "REJECTED"

    # Which status a human approval moves a video to, per checkpoint.
    APPROVALS = {
        IDEA_PROPOSED: IDEA_APPROVED,
        BRIEF_READY: BRIEF_APPROVED,
        SCRIPT_READY: SCRIPT_APPROVED,
        SCRIPT_NEEDS_REVIEW: SCRIPT_APPROVED,    # you accept the script as it is
        CLIPS_NEEDED: SCRIPT_APPROVED,           # the clips are in ai_clips/: production resumes
        NEEDS_HUMAN: SCRIPT_APPROVED,
        READY_FOR_REVIEW: FINAL_APPROVED,
    }


# On YouTube, public or not yet: what analytics, the pillar mix and the reports read.
UPLOADED = (Status.SCHEDULED, Status.PUBLISHED)


# Statuses that wait for you, with what to do (shown by `status`).
WAITING = {
    Status.IDEA_PROPOSED: "approve or reject the idea",
    Status.BRIEF_READY: "read brief.md, then approve",
    Status.SCRIPT_READY: "read script_review.md, then approve",
    Status.SCRIPT_NEEDS_REVIEW: "script below the bar: edit, improve <id>, or approve to accept it",
    Status.EVALUATION_FAILED: "nothing was scored: improve <id> to evaluate again",
    Status.CLIPS_NEEDED: "make the clips in ai_clips/NEEDED.md, then approve",
    Status.NEEDS_HUMAN: "see the last event: show <id>",
    Status.QA_FAILED: "see checklist.md and virality.md, fix, then retry <id>",
    Status.READY_FOR_REVIEW: "watch final.mp4, then approve",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    status TEXT NOT NULL,
    pillar TEXT,
    title TEXT,
    premise TEXT,
    idea TEXT,              -- JSON: full idea proposal incl. signals
    outlier_ratio REAL,
    script TEXT,            -- JSON: current best script
    script_score REAL,
    score_card TEXT,        -- JSON
    timings TEXT,           -- JSON: word timings from the voice stage
    metadata TEXT,          -- JSON: titles, description, tags
    qa TEXT,                -- JSON: last QA report
    youtube_id TEXT,
    publish_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS script_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id INTEGER NOT NULL REFERENCES videos(id),
    version INTEGER NOT NULL,
    script TEXT NOT NULL,
    score REAL,
    score_card TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id INTEGER NOT NULL REFERENCES videos(id),
    snapshot TEXT NOT NULL,     -- analytics.SNAPSHOTS: 6h | 24h | 48h | 7d | 28d
    data TEXT NOT NULL,
    collected_at TEXT NOT NULL,
    UNIQUE(video_id, snapshot)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id INTEGER NOT NULL,
    from_status TEXT,
    to_status TEXT,
    note TEXT,
    at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_videos_status ON videos(status);
CREATE INDEX IF NOT EXISTS idx_script_versions_video ON script_versions(video_id);
CREATE INDEX IF NOT EXISTS idx_events_video ON events(video_id);
"""

JSON_FIELDS = {"idea", "script", "score_card", "timings", "metadata", "qa"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class DB:
    def __init__(self, path: Path):
        self.path = path   # files that belong with the database (run lock, Telegram offset) live beside it
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, timeout=30)   # another ytauto command may hold the file for a moment
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def _decode(self, row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        d = dict(row)
        for k in JSON_FIELDS & d.keys():
            if d[k]:
                d[k] = json.loads(d[k])
        return d

    def create_video(self, status: str, **fields) -> int:
        fields = {k: json.dumps(v) if k in JSON_FIELDS else v for k, v in fields.items()}
        fields.update(status=status, created_at=now(), updated_at=now())
        cols = ", ".join(fields)
        marks = ", ".join("?" * len(fields))
        try:   # the row and its "created" event together, like set_status: never a video without its history
            cur = self.conn.execute(f"INSERT INTO videos ({cols}) VALUES ({marks})", list(fields.values()))
            self._event(cur.lastrowid, None, status, "created", _commit=False)
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        return cur.lastrowid

    def get(self, video_id: int) -> dict | None:
        return self._decode(self.conn.execute("SELECT * FROM videos WHERE id = ?", (video_id,)).fetchone())

    def by_status(self, *statuses: str) -> list[dict]:
        marks = ", ".join("?" * len(statuses))
        rows = self.conn.execute(f"SELECT * FROM videos WHERE status IN ({marks}) ORDER BY id", statuses).fetchall()
        return [self._decode(r) for r in rows]

    def all(self) -> list[dict]:
        return [self._decode(r) for r in self.conn.execute("SELECT * FROM videos ORDER BY id").fetchall()]

    def update(self, video_id: int, _commit: bool = True, **fields) -> None:
        fields = {k: json.dumps(v) if k in JSON_FIELDS else v for k, v in fields.items()}
        fields["updated_at"] = now()
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.conn.execute(f"UPDATE videos SET {sets} WHERE id = ?", [*fields.values(), video_id])
        if _commit:
            self.conn.commit()

    def set_status(self, video_id: int, status: str, note: str = "") -> None:
        """The status and its event are written together: a crash can't leave one without the other."""
        old = self.get(video_id)["status"]
        try:
            self.update(video_id, _commit=False, status=status)
            self._event(video_id, old, status, note, _commit=False)
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def error_streak(self, video_id: int, label: str) -> int:
        """How many times in a row this stage has just failed for this video (events noted "<label> error: ...").
        Any other event in between, such as an approval, a retry or a status change, ends the streak."""
        n = 0
        for e in reversed(self.events(video_id)):
            if not str(e["note"] or "").startswith(f"{label} error:"):
                break
            n += 1
        return n

    def add_script_version(self, video_id: int, script: dict, score: float, score_card: dict) -> int:
        version = 1 + self.conn.execute(
            "SELECT COUNT(*) FROM script_versions WHERE video_id = ?", (video_id,)
        ).fetchone()[0]
        self.conn.execute(
            "INSERT INTO script_versions (video_id, version, script, score, score_card, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (video_id, version, json.dumps(script), score, json.dumps(score_card), now()),
        )
        self.conn.commit()
        return version

    def script_versions(self, video_id: int) -> list[dict]:
        """Every stored version of this video's script, oldest first: {version, script, score, score_card}."""
        rows = self.conn.execute("SELECT version, script, score, score_card FROM script_versions WHERE video_id = ? "
                                 "ORDER BY id", (video_id,)).fetchall()
        return [{"version": r["version"], "script": json.loads(r["script"] or "null"), "score": r["score"],
                 "score_card": json.loads(r["score_card"] or "{}") or {}} for r in rows]

    def rewrite_count(self, video_id: int, labels: tuple[str, ...]) -> int:
        """How many stored script versions of this video were rewrites (their label starts with one of `labels`):
        the across-runs limit counts these, so re-running `improve` can't rewrite a script without end."""
        rows = self.conn.execute("SELECT score_card FROM script_versions WHERE video_id = ?", (video_id,)).fetchall()
        return sum(str((json.loads(r["score_card"] or "{}") or {}).get("label") or "").startswith(labels) for r in rows)

    def save_metrics(self, video_id: int, snapshot: str, data: dict) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO metrics (video_id, snapshot, data, collected_at) VALUES (?, ?, ?, ?)",
            (video_id, snapshot, json.dumps(data), now()),
        )
        self.conn.commit()

    def metrics(self, video_id: int) -> dict[str, dict]:
        rows = self.conn.execute("SELECT snapshot, data FROM metrics WHERE video_id = ?", (video_id,)).fetchall()
        return {r["snapshot"]: json.loads(r["data"]) for r in rows}

    def events(self, video_id: int) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM events WHERE video_id = ? ORDER BY id", (video_id,)).fetchall()
        return [dict(r) for r in rows]

    def note(self, video_id: int, text: str) -> None:
        """Log an event without changing status (errors, manual notes)."""
        status = self.get(video_id)["status"]
        self._event(video_id, status, status, text)

    def _event(self, video_id: int, old: str | None, new: str, note: str, _commit: bool = True) -> None:
        self.conn.execute(
            "INSERT INTO events (video_id, from_status, to_status, note, at) VALUES (?, ?, ?, ?, ?)",
            (video_id, old, new, note, now()),
        )
        if _commit:
            self.conn.commit()

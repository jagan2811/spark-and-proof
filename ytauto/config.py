"""Loads config/*.yaml and .env into one Config object."""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"


def _load_yaml(name: str) -> dict:
    with open(CONFIG_DIR / name, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


@dataclass(frozen=True)
class Config:
    settings: dict
    niche: dict
    rubric: dict
    dry_run: bool
    db_path: Path
    media_dir: Path
    music_dir: Path

    def video_dir(self, video_id: int) -> Path:
        d = self.media_dir / f"{video_id:05d}"
        d.mkdir(parents=True, exist_ok=True)
        return d


def env(name: str, required: bool = False) -> str:
    value = os.environ.get(name, "").strip()
    if required and not value:
        raise RuntimeError(f"Missing {name}: set it in .env (see .env.example)")
    return value


def rubric_problems(rubric: dict) -> list[str]:
    """Everything wrong with a scoring rubric: no criteria, a weight that isn't a positive number, a missing guide,
    or weights that don't sum to 100."""
    criteria = (rubric or {}).get("criteria") or {}
    if not isinstance(criteria, dict) or not criteria:
        return ["no criteria defined"]
    out = []
    for name, c in criteria.items():
        w = (c or {}).get("weight")
        if isinstance(w, bool) or not isinstance(w, (int, float)) or w <= 0:
            out.append(f"{name}: weight must be a positive number, got {w!r}")
        if not str((c or {}).get("guide", "")).strip():
            out.append(f"{name}: guide is missing")
    if not out and abs(sum(c["weight"] for c in criteria.values()) - 100) > 1e-6:
        out.append(f"weights sum to {sum(c['weight'] for c in criteria.values())}, expected 100")
    return out


# settings.yaml values the pipeline's limits and gates depend on: (section, key, lowest, highest). A missing key is
# fine (the code has a default); a present one of the wrong type or outside its range stops the program at startup,
# because a silently wrong limit is how a loop runs for ever or a gate lets everything through.
SETTING_LIMITS = [
    ("upload", "min_days_between", 0, 30), ("upload", "short_delay_days", 0, 6),
    ("scoring", "script_threshold", 1, 100), ("scoring", "max_attempts", 0, 10), ("scoring", "max_total_rewrites", 0, 50),
    ("scoring", "min_gain", 0, 100), ("scoring", "patience", 1, 10), ("scoring", "regression", 0, 10),
    ("scoring", "improve_below", 0, 10), ("scoring", "polish_rounds", 0, 5), ("scoring", "judge_runs", 1, 9),
    ("scoring", "judge_retries", 0, 5), ("scoring", "disagreement", 1, 10),
    ("virality", "min_score", 1, 100), ("virality", "judge_runs", 1, 9), ("virality", "judge_retries", 0, 5),
    ("virality", "auto_revise_rounds", 0, 3), ("virality", "pre_render_margin", 0, 20),
    ("review", "max_rounds", 1, 20), ("pipeline", "max_stage_failures", 1, 20),
    ("llm", "parallel", 1, 8), ("render", "workers", 1, 16), ("render", "fps", 1, 120),
    ("render", "width", 16, 7680), ("render", "height", 16, 4320),
    ("visuals", "min_relevance", 1, 100), ("visuals", "min_subject", 0, 10), ("visuals", "min_accuracy", 0, 10),
    ("visuals", "max_prompt_repairs", 0, 5), ("visuals", "max_clip_attempts", 1, 10), ("visuals", "clip_frames", 2, 12),
    ("visuals", "min_renderable", 0, 10), ("visuals", "min_point_visible", 0, 10), ("visuals", "flow_pilot", 1, 200),
    ("visuals", "pilot_pass_share", 0, 1), ("visuals", "min_clip_relevance", 1, 100),
    ("visuals", "min_visibility", 0, 10), ("visuals", "min_clip_brightness", 0, 255),
    ("review", "max_fallback_share", 0, 1), ("review", "max_card_share", 0, 1), ("review", "min_varied_pace", 0, 1),
    ("review", "max_slow_share", 0, 1), ("review", "pause_seconds", 0.1, 5), ("review", "pauses_per_minute", 0, 10),
    ("review", "min_audible_pauses", 0, 1), ("render", "max_shot_seconds", 1, 60), ("llm", "cli_timeout_minutes", 1, 120),
    ("analytics", "min_views", 1, 1_000_000), ("analytics", "min_impressions", 1, 10_000_000),
    ("analytics", "ctr_floor", 0, 100), ("analytics", "min_hours", 0, 672),
    ("analytics", "lessons_entries", 0, 100), ("analytics", "lessons_chars", 0, 50_000),
]


def settings_problems(settings: dict) -> list[str]:
    out = [f"`{sec}` section is missing" for sec in ("llm", "scoring", "virality", "review", "render", "upload")
           if not isinstance((settings or {}).get(sec), dict)]
    for sec, key, low, high in SETTING_LIMITS:
        v = ((settings or {}).get(sec) or {}).get(key)
        if v is None:
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            out.append(f"{sec}.{key} must be a number, got {v!r}")
        elif not low <= v <= high:
            out.append(f"{sec}.{key} is {v}, outside {low}-{high}")
    for name, low in (((settings or {}).get("scoring") or {}).get("criterion_minimums") or {}).items():
        if isinstance(low, bool) or not isinstance(low, (int, float)) or not 0 <= low <= 10:
            out.append(f"scoring.criterion_minimums.{name} must be 0-10, got {low!r}")
    risks = ((settings or {}).get("visuals") or {}).get("render_risks")
    if risks is not None and (not isinstance(risks, list) or not all(isinstance(r, str) and r.strip() for r in risks)):
        out.append("visuals.render_risks must be a list of non-empty sentences")
    out += cta_problems(((settings or {}).get("render") or {}).get("cta"))
    fade = ((settings or {}).get("render") or {}).get("intro_fade")
    if fade is not None and (isinstance(fade, bool) or not isinstance(fade, (int, float)) or not 0 <= fade <= 1.5):
        out.append(f"render.intro_fade must be 0-1.5 seconds, got {fade!r}")
    u = (settings or {}).get("upload") or {}
    days = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    if u.get("publish_weekday") and str(u["publish_weekday"]).lower() not in days:
        out.append(f"upload.publish_weekday must be a day of the week or \"\", got {u['publish_weekday']!r}")
    if "playlists" in u and not isinstance(u["playlists"], bool):
        out.append("upload.playlists must be true or false")
    if u and u.get("privacy") not in ("private", "unlisted", "public"):
        out.append(f"upload.privacy must be private, unlisted or public, got {u.get('privacy')!r}")
    return out


def cta_problems(c) -> list[str]:
    """render.cta: the call-to-action badge (stages/cta.py). Absent means the defaults."""
    if c is None:
        return []
    if not isinstance(c, dict):
        return ["render.cta must be a mapping"]
    out = []
    if "enabled" in c and not isinstance(c["enabled"], bool):
        out.append("render.cta.enabled must be true or false")
    for key, low, high in (("mid_share", 0, 0.9), ("seconds", 2, 15)):
        v = c.get(key)
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not low <= v <= high):
            out.append(f"render.cta.{key} must be {low}-{high}, got {v!r}")
    for key in ("mid_title", "outro_title"):
        v = c.get(key)
        if v is not None and (not isinstance(v, str) or len(v) > 40):
            out.append(f"render.cta.{key} must be text of at most 40 characters (\"\" for none)")
    return out


@lru_cache(maxsize=1)
def get_config() -> Config:
    load_dotenv(ROOT / ".env")
    rubric = _load_yaml("scoring_rubric.yaml")
    if problems := rubric_problems(rubric):
        raise ValueError("config/scoring_rubric.yaml: " + "; ".join(problems))
    from . import niche as niche_mod
    niche = niche_mod.normalize(_load_yaml("niche.yaml"))
    if problems := niche_mod.problems(niche):
        raise ValueError("config/niche.yaml: " + "; ".join(problems))
    settings = _load_yaml("settings.yaml")
    if problems := settings_problems(settings):
        raise ValueError("config/settings.yaml: " + "; ".join(problems))
    unknown = set((settings.get("scoring") or {}).get("criterion_minimums") or {}) - set(rubric["criteria"])
    if unknown:
        raise ValueError(f"config/settings.yaml: scoring.criterion_minimums names criteria the rubric doesn't have: {sorted(unknown)}")
    return Config(
        settings=settings,
        niche=niche,
        rubric=rubric,
        dry_run=env("DRY_RUN").lower() not in ("0", "false"),   # live only when explicitly DRY_RUN=0
        db_path=Path(env("YTAUTO_DB") or ROOT / "db" / "videos.sqlite"),
        media_dir=Path(env("YTAUTO_MEDIA") or ROOT / "media"),
        music_dir=ROOT / "assets" / "music",
    )

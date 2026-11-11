"""The licence gate: every asset the video uses, checked against what was recorded when it was downloaded.

assets.make_shots writes media/<id>/_review/assets.json: for each stock result, the library it came from (the API
that returned it), its page URL, author and any licence the API reported; AI clips and the intro are recorded as
such. Licence terms per library come from settings.yaml `licensing`; music tracks need their own entry in the music
registry (assets/music/licenses.json). Nothing is treated as licensed because of its file name or key: an asset with
no record, an unknown library or unclear terms fails or goes to a human, and a missing attribution fails.
"""
from __future__ import annotations

import json
from pathlib import Path

from ..config import ROOT, Config

AUDIO = (".mp3", ".wav", ".m4a")
OWN_ORIGINS = {"graphic", "card"}   # drawn by the pipeline: explainer graphics and title cards


def _cfg(cfg: Config) -> dict:
    return cfg.settings.get("licensing") or {}


def music_registry(cfg: Config) -> dict:
    rel = _cfg(cfg).get("music_registry", "assets/music/licenses.json")
    path = ROOT / rel if not Path(rel).is_absolute() else Path(rel)
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except json.JSONDecodeError as e:
        return {"__error__": f"{path.name} is not valid JSON: {e}"}


def _terms(cfg: Config, rec: dict) -> dict | None:
    lic = _cfg(cfg)
    if rec.get("kind") == "ai_clip":
        return lic.get("ai_clip")
    if rec.get("kind") == "own":
        return lic.get("own")
    return (lic.get("providers") or {}).get(str(rec.get("provider", "")).lower())


def check_assets(cfg: Config, shots: list[dict], d: Path, description: str) -> list[dict]:
    """One row per asset used: id, file, source, provider, licence, commercial use, attribution, status
    (VERIFIED | FAILED | NEEDS_HUMAN_REVIEW) and why."""
    path = d / "_review" / "assets.json"
    registry = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    rows, seen = [], set()
    for i, s in enumerate(shots):
        key = s.get("source_key") or ""
        if not key and (s.get("origin") in OWN_ORIGINS or str(s.get("still", "")).startswith(("graphic:", "card:"))):
            key, rec = f"own:{s.get('origin')}", {"kind": "own", "provider": "own", "file": f"shot_{i:03d}.jpg", "page": ""}
        else:
            rec = registry.get(key)
        if key in seen:
            continue
        seen.add(key)
        row = {"asset_id": key or f"shot {i}", "shot": i, "file": (rec or {}).get("file", ""), "source_url": (rec or {}).get("page", ""),
               "provider": (rec or {}).get("provider", ""), "kind": (rec or {}).get("kind", "unknown"), "source_key": key}
        if not key or rec is None:
            rows.append(row | {"license": "", "license_url": "", "commercial": None, "attribution_required": None,
                               "attribution_text": "", "status": "FAILED", "why": "no record of where this asset came from"})
            continue
        terms = _terms(cfg, rec)
        if terms is None:
            rows.append(row | {"license": rec.get("licence", ""), "license_url": "", "commercial": None,
                               "attribution_required": None, "attribution_text": "", "status": "NEEDS_HUMAN_REVIEW",
                               "why": f"no licence terms configured for {rec.get('provider')!r}"})
            continue
        credit = rec.get("credit", "")
        needs_credit = bool(terms.get("attribution_required"))
        status, why = "VERIFIED", f"{terms['license']} via the {rec.get('provider')} API"
        if rec.get("kind") not in ("own", "ai_clip") and not rec.get("page"):
            status, why = "FAILED", "no source page recorded"
        elif not terms.get("commercial"):
            status, why = "FAILED", f"{terms['license']} does not allow commercial use"
        elif needs_credit and (not credit or credit not in description):
            status, why = "FAILED", f"attribution required but \"{credit or 'credit'}\" is not in the description"
        rows.append(row | {"license": terms.get("license", ""), "license_url": terms.get("license_url", ""),
                           "commercial": bool(terms.get("commercial")), "attribution_required": needs_credit,
                           "attribution_text": credit if needs_credit else "", "status": status, "why": why})
    return rows


def check_music(cfg: Config, d: Path, description: str, rendered: bool) -> list[dict]:
    """The track the render used (after it) or every track that could be picked (before it), each against the music
    registry. No music, no rows."""
    if rendered:
        used = json.loads((d / "_review" / "music.json").read_text(encoding="utf-8")) if (d / "_review" / "music.json").exists() else None
        if used is None:
            return [{"asset_id": "music", "status": "NEEDS_HUMAN_REVIEW", "why": "the render did not record which track it used"}]
        tracks = [used["track"]] if used.get("track") else []
    else:
        tracks = sorted(p.relative_to(cfg.music_dir).as_posix() for p in cfg.music_dir.glob("**/*")
                        if p.suffix.lower() in AUDIO) if cfg.music_dir.exists() else []
    reg = music_registry(cfg)
    rows = []
    for t in tracks:
        rec = reg.get(t)
        base = {"asset_id": f"music:{t}", "file": t, "kind": "music"}
        if "__error__" in reg:
            rows.append(base | {"status": "FAILED", "why": reg["__error__"]})
        elif not rec:
            rows.append(base | {"status": "FAILED", "why": f"no entry for {t} in the music registry"})
        elif not all(rec.get(k) for k in ("source_url", "provider", "license")) or rec.get("commercial") is None:
            rows.append(base | {"status": "FAILED", "why": "registry entry is missing source_url, provider, license or commercial"})
        elif not rec["commercial"]:
            rows.append(base | rec | {"status": "FAILED", "why": f"{rec['license']} does not allow commercial use"})
        elif rec.get("attribution_required") and (not rec.get("attribution_text") or rec["attribution_text"] not in description):
            rows.append(base | rec | {"status": "FAILED", "why": "attribution required but not in the description"})
        else:
            rows.append(base | rec | {"status": "VERIFIED", "why": f"{rec['license']} ({rec['provider']})"})
    return rows

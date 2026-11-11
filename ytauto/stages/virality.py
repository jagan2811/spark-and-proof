"""Stage 5c: the pre-publish Virality Score and the mandatory publishing gates (docs/VIRALITY_CHECKLIST.md).

The checklist file is the source of truth for categories, points, items, gate wording and order. Every category,
item and gate carries a stable ID in the file, so items can be reworded or reordered without breaking anything; the
file is validated before every evaluation, and a gate in the file without a check here (or a check here without a
gate in the file) is an error, never skipped.

Score: `virality.judge_runs` independent Claude runs grade every item pass / fail / na against evidence measured
from the render (sampled frames, audio, black and frozen frames, speech vs script vs captions; see evidence.py).
Every run is validated (all items, once each, valid verdicts) and retried; each item's verdict is the majority of the
runs (a tie counts as fail), and categories earn points from those same verdicts. N/A is only allowed where the
checklist says so, and is decided in code. A run that still fails makes the evaluation an EVALUATION_ERROR, not a
lower score.

Gates: each is a function below returning PASS, FAIL, NEEDS_HUMAN_REVIEW, PENDING or ERROR with its evidence.
publishing.decide() turns them into the publishing decision; a high score never overrides a gate.

This score is a prediction. The post-publish performance review (analytics.py) is kept separate and never
changes it."""
from __future__ import annotations

import hashlib
import json
import math
import re
import textwrap
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw
from pydantic import ValidationError

from .. import publishing
from ..config import ROOT, Config
from ..llm import LLM, LLMError, parallel_map
from ..schemas import ItemVerdict, Script, ViralityReview
from . import assets, evidence, licensing
from . import brief as brief_stage
from . import scorer

DOC = ROOT / "docs" / "VIRALITY_CHECKLIST.md"
BANDS = [(90, "Excellent: ready for final review"), (80, "Strong: minor improvements"), (70, "Needs improvement"),
         (50, "Major revisions required"), (0, "Reject: rework the video")]
VALID_VERDICTS = {"pass", "fail", "na"}
FIXERS = {"script", "packaging", "production", "research", "human"}
NA_CONDITIONS = {"no music"}            # the only conditions under which an item may be not applicable
GATE_ITEMS = {"honest": ["B7"]}         # checklist items a gate depends on (validated to exist)
QUALITY_ITEMS = {"honest": ["K2"], "technical": ["A1", "A2", "A3", "P1", "P2"], "settings": ["K1", "K2", "K3", "K4"]}
AFTER_RENDER_GATES = {"inspected", "technical"}
PASS, FAIL, REVIEW, PENDING, ERROR = "PASS", "FAIL", "NEEDS_HUMAN_REVIEW", "PENDING", "ERROR"


class ChecklistError(ValueError):
    pass


# ---------------------------------------------------------------- the checklist

CAT_RE = re.compile(r"^### (\S+?)\. (.+?) [—-] (\d+) points\s*$", re.M)
ITEM_RE = re.compile(r"^- \[ \] \*\*([A-Za-z]+\d+)\*\* (.+?)\s*$")
GATE_RE = re.compile(r"^- \[ \] \*\*gate:([a-z_]+)\*\* (.+?)\s*$")
TAG_RE = re.compile(r"\s*_\((N/A: [^)]+|after render|critical)\)_")


def parse_checklist(text: str) -> tuple[dict, list[str]]:
    """({"version", "categories": [{"cat", "name", "max", "fixed_by", "items": [...]}], "gates": [{"id", "text"}]},
    problems). Items: {"id", "text", "na" (condition or ""), "after_render", "critical"}."""
    problems: list[str] = []
    part2 = re.search(r"^## 2\..*?(?=^## 3\.)", text, re.M | re.S)
    part3 = re.search(r"^## 3\. Mandatory publishing gates(.*?)(?=^## )", text, re.M | re.S)
    if not part2:
        problems.append('no "## 2." checklist section')
    if not part3:
        problems.append('no "## 3. Mandatory publishing gates" section')
    cats = []
    body = part2.group(0) if part2 else ""
    heads = list(CAT_RE.finditer(body))
    for n, m in enumerate(heads):
        block = body[m.end(): heads[n + 1].start() if n + 1 < len(heads) else len(body)]
        fixed = re.search(r"^\*Fixed by: (\w+)\*\s*$", block, re.M)
        items = []
        for line in block.splitlines():
            if not line.startswith("- [ ]"):
                continue
            im = ITEM_RE.match(line)
            if not im:
                problems.append(f"{m.group(1)}: item without a **ID**: {line[:60]}")
                continue
            tags = TAG_RE.findall(im.group(2))
            na = next((t[5:].strip() for t in tags if t.startswith("N/A: ")), "")
            if na and na not in NA_CONDITIONS:
                problems.append(f"{im.group(1)}: unknown N/A condition {na!r} (allowed: {sorted(NA_CONDITIONS)})")
            items.append({"id": im.group(1), "text": TAG_RE.sub("", im.group(2)).strip(), "na": na,
                          "after_render": "after render" in tags, "critical": "critical" in tags})
        cats.append({"cat": m.group(1), "name": m.group(2).strip(), "max": int(m.group(3)),
                     "fixed_by": fixed.group(1) if fixed else "", "items": items})
    gates = []
    for line in (part3.group(1) if part3 else "").splitlines():
        if line.startswith("- [ ]"):
            gm = GATE_RE.match(line)
            if gm:
                gates.append({"id": gm.group(1), "text": gm.group(2)})
            else:
                problems.append(f"gate without a **gate:id**: {line[:60]}")
    parsed = {"version": hashlib.sha1(text.encode("utf-8")).hexdigest()[:12], "categories": cats, "gates": gates}
    return parsed, problems + checklist_problems(parsed)


def checklist_problems(parsed: dict) -> list[str]:
    cats, gates = parsed["categories"], parsed["gates"]
    out = [] if cats else ["no categories found"]
    cids = [c["cat"] for c in cats]
    out += [f"duplicate category ID {c}" for c in sorted({c for c in cids if cids.count(c) > 1})]
    iids = [i["id"] for c in cats for i in c["items"]]
    out += [f"duplicate item ID {i}" for i in sorted({i for i in iids if iids.count(i) > 1})]
    for c in cats:
        if c["max"] <= 0:
            out.append(f"category {c['cat']} has {c['max']} points")
        if not c["items"]:
            out.append(f"category {c['cat']} has no items")
        if c["fixed_by"] not in FIXERS:
            out.append(f"category {c['cat']}: '*Fixed by: ...*' must be one of {sorted(FIXERS)}")
    if cats and sum(c["max"] for c in cats) != 100:
        out.append(f"category points sum to {sum(c['max'] for c in cats)}, not 100")
    gids = [g["id"] for g in gates]
    out += [f"duplicate gate ID {g}" for g in sorted({g for g in gids if gids.count(g) > 1})]
    out += [f"gate {g} has no check in code" for g in gids if g not in GATES]
    out += [f"gate {g} is checked in code but missing from the checklist" for g in GATES if g not in gids]
    out += [f"gate {g} depends on item {i}, which the checklist doesn't have" for g, ids in GATE_ITEMS.items() for i in ids if i not in iids]
    return out


def load_checklist(path: Path | None = None) -> dict:
    """The parsed checklist; raises ChecklistError listing every problem rather than scoring a broken checklist."""
    path = path or DOC
    if not path.exists():
        raise ChecklistError(f"{path} is missing")
    parsed, problems = parse_checklist(path.read_text(encoding="utf-8"))
    if problems:
        raise ChecklistError(f"{path.name} is invalid: " + "; ".join(problems))
    return parsed


def checklist() -> tuple[list[dict], list[str]]:
    """(categories, gate texts), for older callers."""
    c = load_checklist()
    return c["categories"], [g["text"] for g in c["gates"]]


def band(score: float) -> str:
    return next(label for floor, label in BANDS if score >= floor)


# ---------------------------------------------------------------- evidence for the judge

def has_music(cfg: Config, d: Path, rendered: bool) -> bool:
    used = d / "_review" / "music.json"
    if rendered and used.exists():
        return bool(json.loads(used.read_text(encoding="utf-8")).get("track"))
    return cfg.music_dir.exists() and any(p.suffix.lower() in licensing.AUDIO for p in cfg.music_dir.glob("**/*"))


def packaging_sheet(meta: dict, d: Path, out: Path) -> tuple[Path | None, list[str]]:
    """Every thumbnail at full size and at phone size (168 px wide), with every title; the chosen ones marked."""
    title, thumb, problems = publishing.chosen(meta)
    thumbs = [t for t in meta.get("thumbnails", [])]
    missing = [t for t in thumbs if not (d / t).exists()]
    problems += [f"thumbnail file {t} is missing" for t in missing]
    if not thumbs:
        problems.append("no thumbnails")
        return None, problems
    pack = Image.new("RGB", (660 * len(thumbs), 680), (255, 255, 255))
    draw = ImageDraw.Draw(pack)
    for n, t in enumerate(thumbs):
        if (d / t).exists():
            img = assets.load_image(d / t).convert("RGB")
            pack.paste(img.resize((640, 360)), (n * 660, 0))
            pack.paste(img.resize((168, 94)), (n * 660, 400))
        draw.text((n * 660 + 6, 365), f"Thumbnail {n + 1}" + (" (chosen)" if t == thumb else ""), font=assets.font(22), fill=(0, 0, 0))
        draw.text((n * 660 + 180, 430), "<- phone size", font=assets.font(20), fill=(90, 90, 90))
    y = 510
    for n, t in enumerate(meta.get("titles", [])[:5]):
        draw.text((6, y), textwrap.shorten(f"{n + 1}. {t}" + ("  (chosen)" if t == title else ""), 110), font=assets.font(22), fill=(0, 0, 0))
        y += 32
    path = out / "packaging.jpg"
    pack.save(path, quality=88)
    return path, problems


def _facts(cfg: Config, script: Script, video: dict, shots: list[dict], qa_report: dict, quality: dict, ev: dict) -> str:
    """Measured facts for the judge, each labelled measured, planned or not measured."""
    total = sum(s["duration"] for s in shots)
    stills = [s for s in shots if "clip" not in s]
    runs, cur = [], 0.0
    for n, s in enumerate(shots):
        same = n and s.get("still") and s.get("still") == shots[n - 1].get("still")
        cur = cur + s["duration"] if same else s["duration"]
        if s.get("still"):
            runs.append(cur)
    out = [f"Frames: {len(ev.get('frames', []))} sampled frames (opening and ending separately, the rest spread over the "
           f"video and after shot changes); not every frame was seen.",
           f"Plan: {total / 60:.1f} min, {len(shots)} shots, {len(shots) - len(stills)} moving clips, {len(stills)} graphics or "
           f"held frames; longest planned time on one picture {max(runs, default=0):.1f} s.",
           "Narration: one AI narrator voice (Kokoro TTS; it can't stress single words). Planned delivery marks are in the script."]
    if ev.get("rendered"):
        a, p, s, c = ev.get("audio"), ev.get("picture"), ev.get("speech"), ev.get("captions")
        if a:
            out.append(f"MEASURED audio: {a['integrated_lufs']:.1f} LUFS (target {a['target_lufs']}), true peak "
                       f"{a['true_peak_dbtp'] if a['true_peak_dbtp'] is not None else 'n/a'} dBTP, {len(a['gaps'])} unplanned "
                       f"silence(s); narration {a['narration_lufs']} LUFS; music "
                       + (f"about {a['narration_over_music_db']} dB under the narration (estimate from the track and mix gain)"
                          if a.get("narration_over_music_db") is not None else "none"))
        if p:
            out.append(f"MEASURED picture: {len(p['black'])} black stretch(es) ({len(p['unexpected_black'])} unexpected), "
                       f"{len(p['freeze'])} frozen stretch(es) ({len(p['unexpected_freeze'])} unexpected), {len(p['scenes'])} scene changes.")
        if s:
            out.append(f"MEASURED speech: {len(s['missing'])} line(s) not heard, {len(s['uncertain'])} uncertain, "
                       f"{len(s['timing'])} off their timing, repeated phrases: {s['repeated'][:3] or 'none'}.")
        if c:
            out.append(f"MEASURED captions: {c['cues']} cues; " + ("; ".join(c["problems"]) or "match the speech and are in sync."))
        out += [f"NOT MEASURED: {x}" for x in ev.get("not_measured", [])]
        out.append("Technical QA: " + "; ".join(f"{x['name']} {'ok' if x['ok'] else 'FAILED'} ({x['detail']})" for x in qa_report.get("checks", [])))
    else:
        out.append("NOT MEASURED YET: picture, sound, speech and captions (this check runs before the render).")
    out.append("Quality checklist: " + "; ".join(f"{i['id']} {'ok' if i['ok'] else 'FAILED'}: {i['detail'][:90]}" for i in quality.get("items", [])))
    idea = video.get("idea") or {}
    topic = idea.get("topic_score") or {}
    out.append(f"Topic research: source video beat its channel {video.get('outlier_ratio') or 0:.0f}x; "
               f"why it should perform: {idea.get('why_it_will_perform', 'n/a')}; central question: "
               f"{idea.get('central_question') or 'n/a'}; topic-selection score at checkpoint 1: "
               + (f"{topic['score']}/100" if topic.get("score") is not None else "not scored")
               + (f" (flags: {'; '.join(topic['flags'])})" if topic.get("flags") else "") + ".")
    return "\n".join(out)


def _script_text(script: Script) -> str:
    out = []
    for sec in script.sections:
        out.append(f"## {sec.heading}")
        for l in sec.lines:
            mark = f"[{l.pace}, pause {l.pause_after:g}s]" if l.pace != "normal" or abs(l.pause_after - 0.3) > 0.01 else ""
            out.append(f"{mark} {l.narration}".strip() + (f"  (on screen: {l.on_screen_text})" if l.on_screen_text else ""))
    return "\n".join(out)


# ---------------------------------------------------------------- scoring

def _vset(cfg: Config) -> dict:
    return {"judge_runs": 3, "judge_retries": 1, "min_score": 80} | (cfg.settings.get("virality") or {})


def run_problems(review: ViralityReview, ids: list[str]) -> list[str]:
    """Why a judge run can't be used: items missing, unknown or repeated, or a verdict outside pass/fail/na."""
    got = [v.id.strip().upper() for v in review.items]
    want = {i.upper() for i in ids}
    out = [f"missing {', '.join(sorted(want - set(got)))}"] if want - set(got) else []
    out += [f"unknown item {g}" for g in sorted(set(got) - want)]
    out += [f"item {g} given twice" for g in sorted({g for g in got if got.count(g) > 1})]
    out += [f"{v.id}: verdict {v.verdict!r}" for v in review.items if v.verdict.strip().lower() not in VALID_VERDICTS]
    return out


def _attempt(cfg: Config, name: str, call: Callable, problems: Callable | None = None) -> tuple[object, str]:
    tries = 1 + max(0, int(_vset(cfg)["judge_retries"]))
    last = ""
    for _ in range(tries):
        try:
            result = call()
        except (LLMError, ValidationError) as e:
            last = f"{type(e).__name__}: {e}"
            continue
        bad = problems(result) if problems else []
        if not bad:
            return result, ""
        last = "invalid answer: " + "; ".join(bad)
    return None, f"{name} failed after {tries} tries ({last[:300]})"


def consensus(item: dict, verdicts: list[ItemVerdict]) -> dict:
    """Majority verdict of the runs (a tie counts as fail), the agreement, and a reason and fix from a run that
    gave the majority verdict. N/A where the checklist doesn't allow it counts as fail and is flagged."""
    votes = []
    for v in verdicts:
        verdict = v.verdict.strip().lower()
        if verdict == "na" and not item["na"]:
            verdict = "fail"   # not applicable isn't allowed here: never a free pass
        votes.append((verdict, v))
    counts = {k: sum(x == k for x, _ in votes) for k in VALID_VERDICTS}
    top = max(counts.values())
    leaders = [k for k in ("fail", "pass", "na") if counts[k] == top]
    final = "fail" if len(leaders) > 1 and "fail" in leaders else leaders[0]
    rep = next(v for x, v in votes if x == final)
    flagged = [v.id for v in verdicts if v.verdict.strip().lower() == "na" and not item["na"]]
    return {"id": item["id"], "text": item["text"], "verdict": final, "status": final.upper(),
            "votes": [{"verdict": x, "reason": v.reason, "fix": v.fix} for x, v in votes],
            "agreement": round(top / len(votes), 2), "disputed": top < len(votes), "critical": item["critical"],
            # No strict majority (a tie): the verdict is a coin toss, so a critical item like this goes to you. With
            # two runs this is the same as "disputed"; with three, a 2-1 vote is a decision, not a dispute.
            "contested": top * 2 <= len(votes),
            "reason": rep.reason + (" (a judge marked it N/A, which this item doesn't allow)" if flagged else ""),
            "fix": next((v.fix for x, v in votes if x == "fail" and v.fix), rep.fix) if final == "fail" else ""}


def score(cfg: Config, llm: LLM, script: Script, video: dict, shots: list[dict], meta: dict, qa_report: dict,
          quality: dict, d: Path, rendered: bool = True, ev: dict | None = None) -> dict:
    """The Virality evaluation. `status`: SCORED (on the render), PRELIMINARY (before it) or EVALUATION_ERROR.
    Every checklist item is in `items` with a status: PASS, FAIL, NA or NOT_SCORED."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    base = {"video_id": video.get("id"), "rendered": rendered, "evaluated_at": now, "render_id": publishing.render_id(d) if rendered else None}
    try:
        cl = load_checklist()
    except ChecklistError as e:
        return base | {"score": 0.0, "band": band(0), "status": publishing.EVALUATION_ERROR, "errors": [str(e)],
                       "categories": [], "items": [], "summary": "Not scored: the checklist is invalid.", "checklist_version": None,
                       "disputed": [], "critical_disputes": [], "runs": 0}
    ev = ev if ev is not None else evidence.collect(cfg, d, script, video.get("timings") or {}, shots, rendered)
    errors = list(ev.get("errors", []))
    music = has_music(cfg, d, rendered)
    fixed: dict[str, dict] = {}
    for c in cl["categories"]:
        for i in c["items"]:
            if i["na"] == "no music" and not music:
                fixed[i["id"]] = {"verdict": "na", "status": "NA", "reason": "the video has no music (decided in code)"}
            elif i["after_render"] and not rendered:
                fixed[i["id"]] = {"verdict": "not_scored", "status": "NOT_SCORED", "reason": "needs the finished render"}
    asked = [i for c in cl["categories"] for i in c["items"] if i["id"] not in fixed]
    out = Path(ev["dir"]) if ev.get("dir") else d / "_review"
    out.mkdir(parents=True, exist_ok=True)
    pack, pack_problems = packaging_sheet(meta, d, out)
    images = [Path(p) for p in ev.get("sheets", [])][:4] + ([pack] if pack else [])
    title = publishing.chosen(meta)[0] or ""
    prompt = (
        "Grade this video against every checklist item below: pass, fail, or na. Use na ONLY for an item marked "
        "[N/A allowed] when its condition holds; anything else that doesn't apply is a fail with the reason. Judge the "
        + ("rendered video, not the intentions: the images are sampled frames of final.mp4 with timestamps (opening and "
           "ending on the first sheet), then the thumbnails at full and phone size with every title. "
           if rendered else "PLANNED video: the frames are the planned shots, without labels or motion, so this is a "
           "preliminary estimate. ")
        + "Use the script exactly as narrated and the measured facts; anything marked NOT MEASURED is not evidence. "
          "Be strict and specific; a pass must be earned. For every fail give a concrete fix, with a timestamp or "
          "line where it applies. Return every item exactly once.\n\nChecklist items:\n"
        + "\n".join(f"{i['id']}: {i['text']}" + (" [N/A allowed]" if i["na"] else "") for i in asked)
        + f"\n\nChosen title: {title}\nAll titles: {meta.get('titles')}\nThumbnail texts: {meta.get('thumbnail_texts')}\n\n"
          f"Measured facts:\n{_facts(cfg, script, video, shots, qa_report, quality, ev)}\n\nScript as narrated:\n{_script_text(script)}")
    wanted = int(_vset(cfg)["judge_runs"] or 0)
    runs: list[dict[str, ItemVerdict]] = []
    summaries = []
    if wanted < 1:
        errors.append("virality.judge_runs is 0: nothing was judged")
    def one_run(_: int):
        return _attempt(cfg, "Virality judge", lambda: llm.parse(
            system="You are the pre-publish reviewer for an evidence-based YouTube science channel. You did not make this video.",
            prompt=prompt, schema=ViralityReview, effort=cfg.settings["llm"]["judge_effort"], images=images,
            fake=lambda: _fake_review(asked)), lambda r: run_problems(r, [i["id"] for i in asked]))

    # The runs are independent, so they go at the same time (llm.parallel calls at once).
    for result, err in parallel_map(cfg, one_run, range(max(0, wanted))):
        if result is None:
            errors.append(err)
            continue
        runs.append({v.id.strip().upper(): v for v in result.items})
        summaries.append(result.summary)

    items, cats = [], []
    for c in cl["categories"]:
        rows = []
        for i in c["items"]:
            if i["id"] in fixed:
                rows.append({"id": i["id"], "text": i["text"], "votes": [], "agreement": None, "disputed": False,
                             "critical": i["critical"], "fix": "", **fixed[i["id"]]})
            elif runs:
                rows.append(consensus(i, [r[i["id"].upper()] for r in runs]))
            else:
                rows.append({"id": i["id"], "text": i["text"], "verdict": "not_scored", "status": "NOT_SCORED", "votes": [],
                             "agreement": None, "disputed": False, "critical": i["critical"], "reason": "no judge run succeeded", "fix": ""})
        applicable = [r for r in rows if r["verdict"] in ("pass", "fail")]
        passed = sum(r["verdict"] == "pass" for r in applicable)
        points = c["max"] * passed / len(applicable) if applicable else 0.0
        cats.append({"cat": c["cat"], "name": c["name"], "max": c["max"], "fixed_by": c["fixed_by"], "points": round(points, 1),
                     "applicable": len(applicable), "passed": passed, "failed": len(applicable) - passed,
                     "na": sum(r["verdict"] == "na" for r in rows), "not_scored": sum(r["verdict"] == "not_scored" for r in rows)})
        items += [r | {"cat": c["cat"]} for r in rows]
    total = round(min(100.0, max(0.0, sum(c["points"] for c in cats))), 1)
    if not math.isfinite(total):
        errors.append("the score is not a finite number")
        total = 0.0
    disputed = [r["id"] for r in items if r["disputed"]]
    critical = [r["id"] for r in items if r.get("contested", r["disputed"]) and r["critical"]]
    status = publishing.EVALUATION_ERROR if errors and (rendered or not runs) else ("SCORED" if rendered else "PRELIMINARY")
    fails = [r for r in items if r["verdict"] == "fail"]
    summary = (f"{len(runs)} of {wanted} judge run(s) succeeded. {sum(r['verdict'] == 'pass' for r in items)} passed, "
               f"{len(fails)} failed, {sum(r['verdict'] == 'na' for r in items)} not applicable, "
               f"{sum(r['verdict'] == 'not_scored' for r in items)} not scored. "
               + (f"Judges disagreed on {', '.join(disputed)}. " if disputed else "Judges agreed on every item. ")
               + ("Weakest: " + ", ".join(f"{c['cat']} {c['points']:g}/{c['max']}" for c in sorted(cats, key=lambda c: c['points'] / c['max'])[:2]) + ". ")
               + (" Judge notes: " + " / ".join(dict.fromkeys(s.strip()[:300] for s in summaries if s.strip())) if summaries else ""))
    return base | {"score": total, "band": band(total), "status": status, "errors": errors, "checklist_version": cl["version"],
                   "packaging_problems": pack_problems,
                   "categories": cats, "items": items, "runs": len(runs), "judge_runs": wanted, "disputed": disputed,
                   "critical_disputes": critical, "summary": summary, "evidence": evidence.summary(ev),
                   "frame_note": f"{len(ev.get('frames', []))} sampled frames reviewed, not every frame"}


# ---------------------------------------------------------------- the mandatory gates

class Ctx:
    """Everything the gate checks look at, gathered once."""

    def __init__(self, cfg, llm, script, meta, qa_report, quality, vir, shots, d, rendered, video):
        self.cfg, self.llm, self.script, self.meta, self.qa, self.quality = cfg, llm, script, meta, qa_report, quality
        self.vir, self.shots, self.d, self.rendered, self.video = vir, shots, d, rendered, video
        self.q = {i["id"]: i for i in quality.get("items", [])}
        self.item = {i["id"]: i for i in vir.get("items", [])}
        self.claims: list[dict] | None = None
        self.claims_error = ""
        self.licences: list[dict] | None = None

    def quality_ok(self, ids: list[str]) -> tuple[str, list[str]]:
        missing = [i for i in ids if i not in self.q]
        if missing:
            return REVIEW, [f"quality item {i} was not checked" for i in missing]
        bad = [f"{i}: {self.q[i]['detail'][:100]}" for i in ids if not self.q[i]["ok"]]
        return (FAIL if bad else PASS), bad


def gate_facts(x: Ctx) -> tuple[str, str, str]:
    """Every claim mapped to the brief and research dossier. CONTRADICTED fails; a critical claim that is
    UNSUPPORTED or NEEDS_HUMAN_REVIEW, or no evidence to check against, needs you."""
    src = scorer.evidence_for(x.video, brief_stage.load(x.d), x.d) if x.video else ""
    if not src.strip():
        x.claims = []
        return REVIEW, "NOT_CHECKED: no brief or research dossier to check the claims against", "check the facts yourself or add research"
    # The check reads only the evidence, title, thumbnail text and script lines: unchanged inputs reuse the last answer
    # (the biggest single call, and re-run on every restart).
    key = hashlib.sha1("\n".join([src, x.script.title, x.script.thumbnail_text, scorer._numbered(x.script)]).encode("utf-8")).hexdigest()
    cache = x.d / "_review" / "claims_cache.json"
    got = None
    try:
        saved = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
        if saved.get("key") == key:
            got = scorer.ClaimVerification.model_validate(saved["result"])
    except (ValueError, KeyError, ValidationError, OSError):
        got = None
    if got is None:
        got, err = _attempt(x.cfg, "Fact check", lambda: scorer.verify_claims(x.cfg, x.llm, x.script, src),
                            lambda r: [] if r.claims else ["no claims returned"])
        if got is None:
            x.claims_error = err
            return ERROR, err, "re-run the evaluation"
        if not x.cfg.dry_run:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({"key": key, "result": got.model_dump()}, ensure_ascii=False), encoding="utf-8")
    claims = scorer.tidy_claims(got.claims)
    x.claims = [c.model_dump() for c in claims]
    wrong = [c for c in claims if c.status == "CONTRADICTED"]
    review = [c for c in claims if c.critical and c.status in ("UNSUPPORTED", "NEEDS_HUMAN_REVIEW")]
    partial = [c for c in claims if c.status == "PARTIALLY_VERIFIED" or (not c.critical and c.status == "UNSUPPORTED")]
    counts = ", ".join(f"{sum(c.status == s for c in claims)} {s}" for s in ("VERIFIED", "PARTIALLY_VERIFIED", "UNSUPPORTED",
                                                                               "CONTRADICTED", "NEEDS_HUMAN_REVIEW"))
    if wrong:
        return FAIL, f"{len(wrong)} claim(s) contradicted by the sources ({counts})", "correct: " + "; ".join(c.claim[:80] for c in wrong[:3])
    if review:
        return REVIEW, f"{len(review)} critical claim(s) without support ({counts})", "add a source or cut: " + "; ".join(c.claim[:80] for c in review[:3])
    return PASS, f"{len(claims)} claims checked ({counts})" + (f"; {len(partial)} flagged to tighten" if partial else ""), ""


def gate_licences(x: Ctx) -> tuple[str, str, str]:
    desc = x.meta.get("description", "")
    rows = licensing.check_assets(x.cfg, x.shots, x.d, desc) + licensing.check_music(x.cfg, x.d, desc, x.rendered)
    x.licences = rows
    bad = [r for r in rows if r["status"] == "FAILED"]
    unsure = [r for r in rows if r["status"] == "NEEDS_HUMAN_REVIEW"]
    ai = sum(r.get("kind") == "ai_clip" for r in rows)
    note = f"{len(rows)} asset(s): {len(rows) - len(bad) - len(unsure)} verified ({ai} AI-generated)"
    if bad:
        return FAIL, f"{note}; {len(bad)} failed: " + "; ".join(f"{r['asset_id']}: {r['why']}" for r in bad[:4]), "replace or license these assets"
    if unsure:
        return REVIEW, f"{note}; {len(unsure)} unclear: " + "; ".join(f"{r['asset_id']}: {r['why']}" for r in unsure[:4]), "check these licences"
    return PASS, note, ""


def gate_honest(x: Ctx) -> tuple[str, str, str]:
    status, bad = x.quality_ok(QUALITY_ITEMS["honest"])
    items = [x.item.get(i) for i in GATE_ITEMS["honest"]]
    if any(i is None or i["verdict"] == "not_scored" for i in items):
        return REVIEW, "the packaging-honesty items were not scored", "rescore"
    misleading = [i for i in items if i["verdict"] == "fail"]
    disputed = [i for i in items if i.get("contested", i["disputed"])]
    wrong = [c for c in (x.claims or []) if c["status"] == "CONTRADICTED"]
    if misleading or status == FAIL or wrong:
        return FAIL, "; ".join([f"{i['id']} failed: {i['reason'][:120]}" for i in misleading] + bad
                               + [f"contradicted claim: {c['claim'][:80]}" for c in wrong[:2]]), "fix the packaging or the claim"
    if disputed or status == REVIEW:
        return REVIEW, "; ".join([f"judges disagree on {i['id']}" for i in disputed] + bad), "decide whether the packaging is honest"
    return PASS, "title and thumbnail judged not misleading (B7, K2); no contradicted claims", ""


def gate_disclosure(x: Ctx) -> tuple[str, str, str]:
    """Is YouTube's altered/synthetic disclosure needed for what is actually in the video, and is it set?"""
    rules = (x.cfg.settings.get("virality") or {}).get("disclosure") or {}
    declared = bool((x.cfg.settings.get("upload") or {}).get("contains_synthetic_media"))
    reg_path = x.d / "_review" / "assets.json"
    registry = json.loads(reg_path.read_text(encoding="utf-8")) if reg_path.exists() else {}
    used = {s.get("source_key") for s in x.shots}
    realistic = sorted({s.get("origin") for s in x.shots if s.get("origin") in set(rules.get("realistic_origins", ["ai_clip"]))}
                       | {k for k in used if (registry.get(k) or {}).get("kind") == "ai_clip"})
    unclear = sorted({s.get("origin") for s in x.shots if s.get("origin") in set(rules.get("unclear_origins", []))})
    voice = x.cfg.settings["voice"]["provider"] in ("kokoro", "elevenlabs") and rules.get("ai_voice_requires", True)
    reasons = ([f"realistic AI footage ({', '.join(map(str, realistic))})"] if realistic else []) + (["an AI narrator voice"] if voice else [])
    if reasons and not declared:
        return FAIL, f"disclosure required for {' and '.join(reasons)}, but upload.contains_synthetic_media is false", "set it to true"
    if unclear and not declared:
        return REVIEW, f"content of unclear realism ({', '.join(unclear)}) and no disclosure set", "decide whether to disclose"
    if reasons:
        return PASS, f"disclosure set; required for {' and '.join(reasons)}", ""
    return PASS, "no realistic synthetic content found" + ("; disclosure set anyway (allowed)" if declared else "; none set"), ""


def gate_inspected(x: Ctx) -> tuple[str, str, str]:
    ev = x.vir.get("evidence") or {}
    if not x.rendered:
        return PENDING, "needs the finished render", ""
    if ev.get("errors"):
        return ERROR, "evidence could not be collected: " + "; ".join(ev["errors"][:3]), "re-run the evaluation"
    reviewed = (x.d / "_review" / "issues.json").exists() and bool(x.quality.get("items"))
    if not reviewed:
        return REVIEW, "the frame-by-frame quality review has no record", "re-run the quality review"
    frames = ev.get("frames", [])
    return PASS, (f"systematic inspection, not a full watch: {len(frames)} sampled frames from 0:00 to the end "
                  f"(opening and ending separately) reviewed by the judges, every shot reviewed by the quality checklist, "
                  f"and the whole file scanned for black and frozen frames"), ""


def gate_technical(x: Ctx) -> tuple[str, str, str]:
    if not x.rendered:
        return PENDING, "needs the finished render", ""
    ev = x.vir.get("evidence") or {}
    t = evidence.settings(x.cfg)["transcript"]
    problems = [c["name"] + ": " + c["detail"] for c in x.qa.get("checks", []) if not c["ok"]]
    status, bad = x.quality_ok(QUALITY_ITEMS["technical"])
    problems += bad if status == FAIL else []
    a, p, s, c = ev.get("audio"), ev.get("picture"), ev.get("speech"), ev.get("captions")
    if a is None or p is None:
        return ERROR, "audio or picture measurements are missing", "re-run the evaluation"
    problems += a["problems"]
    problems += [f"unexpected black {b['start']:.1f}-{b['end']:.1f} s" for b in p["unexpected_black"]]
    problems += [f"frozen {f['start']:.1f}-{f['end']:.1f} s ({f['why']})" for f in p["unexpected_freeze"]]
    review, notes = [], []
    if s is None or c is None:
        if t["required"]:
            review.append("narration and captions were not checked against the audio: " + "; ".join(ev.get("not_measured", [])[:1]))
    else:
        # Confirmed errors fail; small, rare slips (a second off, a name the recogniser mishears) are noted, and
        # only fail or need you when they are large or common.
        share, worst = t["max_flag_share"], t["max_offset_s"]
        n_lines, n_cues = max(1, len(s["lines"])), max(1, c.get("cues", 0))
        problems += [f"line {r['line']} not heard (match {r['match']})" for r in s["missing"]]
        problems += [f"line {r['line']} is {r['drift_s']:+.1f} s off" for r in s["timing"] if abs(r["drift_s"]) > worst]
        problems += [f"repeated narration: {r}" for r in s["repeated"][:3]]
        if c.get("cues") == 0 and c["problems"]:
            problems += c["problems"]
        if c.get("mismatched_n", 0) > share * n_cues:
            problems.append(f"{c['mismatched_n']} of {c['cues']} captions don't match the speech")
        if c.get("worst_offset_s", 0) > worst:
            problems.append(f"a caption is {c['worst_offset_s']:.1f} s off the speech")
        if c.get("uncovered_n", 0) > share * max(1, c.get("words", 0)):
            problems.append(f"{c['uncovered_n']} spoken words have no caption")
        if len(s["uncertain"]) > share * n_lines:
            review += [f"line {r['line']} uncertain (match {r['match']}): recognition or narration" for r in s["uncertain"]]
        notes = ([f"{len(s['uncertain'])} line(s) uncertain (likely names the recogniser mishears)"] if s["uncertain"] else [])             + ([f"{len(s['timing'])} line(s) up to {max(abs(r['drift_s']) for r in s['timing']):.1f} s off"] if s["timing"] else [])             + ([f"captions: {'; '.join(c['problems'])}"] if c["problems"] and not problems else [])
    review += bad if status == REVIEW else []
    if problems or status == FAIL:
        return FAIL, "; ".join(problems[:8]), "fix and re-render"
    if review or status == REVIEW:
        return REVIEW, "; ".join(review[:6]), "listen to these lines" if s else "install faster-whisper or check by ear"
    noted = ("; noted, under the limits: " + "; ".join(notes)) if s and notes else ""
    return PASS, (f"QA passed; {a['integrated_lufs']:.1f} LUFS, true peak {a['true_peak_dbtp']} dBTP; no unexpected black or "
                  f"frozen frames; " + ("every line heard, captions match the speech" if s else "speech not checked (not required)")
                  + noted), ""


def gate_settings(x: Ctx) -> tuple[str, str, str]:
    status, bad = x.quality_ok(QUALITY_ITEMS["settings"])
    u = x.cfg.settings.get("upload") or {}
    title, thumb, problems = publishing.chosen(x.meta)
    problems = bad + problems
    if thumb and not (x.d / thumb).exists():
        problems.append(f"thumbnail {thumb} is missing")
    if title and len(title) > 100:
        problems.append("title is over YouTube's 100 characters")
    if len(x.meta.get("description", "")) > 5000:
        problems.append("description is over YouTube's 5000 characters")
    if len(",".join(x.meta.get("tags", []))) > 500:
        problems.append("tags are over YouTube's 500 characters")
    if u.get("privacy") != "private":
        problems.append(f"privacy is {u.get('privacy')!r}; a scheduled upload must be private")
    if u.get("made_for_kids", False):
        problems.append("made for kids is set")
    if problems or status == FAIL:
        return FAIL, "; ".join(problems[:6]), "fix the metadata or settings"
    if status == REVIEW:
        return REVIEW, "; ".join(bad), "re-run the quality checklist"
    return PASS, "titles, thumbnail, description and tags pass; not made for kids; private with a scheduled publish", ""


def gate_human_approval(x: Ctx) -> tuple[str, str, str]:
    vid = (x.video or {}).get("id", x.vir.get("video_id"))
    g = publishing.approval_gate(x.cfg, {**(x.video or {}), "id": vid, "metadata": x.meta}, x.d)   # the metadata being evaluated
    return g["status"], g["evidence"], g["action"]


GATES: dict[str, Callable[[Ctx], tuple[str, str, str]]] = {
    "facts": gate_facts, "licences": gate_licences, "honest": gate_honest, "disclosure": gate_disclosure,
    "inspected": gate_inspected, "technical": gate_technical, "settings": gate_settings, "human_approval": gate_human_approval}


def gates(cfg: Config, llm: LLM, script: Script, meta: dict, qa_report: dict, quality: dict, vir: dict,
          shots: list[dict], d: Path, rendered: bool = True, video: dict | None = None) -> list[dict]:
    """Every mandatory gate, in checklist order: {"id", "gate", "status", "ok", "evidence", "action"}. Before the
    render, the gates about the finished file are PENDING."""
    try:
        cl = load_checklist()
    except ChecklistError as e:
        return [{"id": "checklist", "gate": "The checklist is valid", "status": ERROR, "ok": False, "evidence": str(e), "action": "fix it"}]
    x = Ctx(cfg, llm, script, meta, qa_report, quality, vir, shots, d, rendered, video)
    out = []
    for g in cl["gates"]:
        try:
            status, ev, action = GATES[g["id"]](x)
        except Exception as e:   # a check that crashes is an error, never a pass
            status, ev, action = ERROR, f"{type(e).__name__}: {e}", "fix the check and re-run"
        out.append({"id": g["id"], "gate": g["text"], "status": status, "ok": status == PASS, "detail": ev, "evidence": ev,
                    "action": action, **({"claims": x.claims} if g["id"] == "facts" and x.claims is not None else {})})
    for g in out:
        if g["id"] == "licences" and x.licences is not None:
            g["assets"] = x.licences
    return out


def ready_for_human(vir: dict, gate_list: list[dict]) -> bool:
    """Everything passed except your approval."""
    return publishing.decide(vir, gate_list, ignore_approval=True)["status"] == publishing.APPROVED


# ---------------------------------------------------------------- revisions by responsibility

def _fixes(vir: dict, fixed_by: str) -> list[str]:
    owner = {c["cat"]: c.get("fixed_by", "") for c in vir.get("categories", [])}
    return [f"{i['text']} (failed: {i['reason']}). Fix: {i['fix']}" for i in vir.get("items", [])
            if i["verdict"] == "fail" and owner.get(i.get("cat")) == fixed_by and i.get("fix")]


def revision_fixes(vir: dict) -> list[str]:
    """Failed items a script rewrite can address."""
    return _fixes(vir, "script")


def packaging_fixes(vir: dict) -> list[str]:
    return _fixes(vir, "packaging")


def production_fixes(vir: dict) -> list[str]:
    return _fixes(vir, "production")


def research_notes(vir: dict) -> list[str]:
    return _fixes(vir, "research")


def category(vir: dict, fixed_by: str) -> dict | None:
    return next((c for c in vir.get("categories", []) if c.get("fixed_by") == fixed_by), None)


# ---------------------------------------------------------------- the report

def _cell(x) -> str:
    return str(x if x is not None else "").replace("|", "/").replace("\n", " ")


def _agree(i: dict) -> str:
    if i.get("agreement") is None:
        return "-"
    return f"{i['agreement']:.0%}" + (" DISPUTED" if i.get("disputed") else "")


def write_report(vir: dict, gate_list: list[dict], rounds: list[str], path: Path, decision: dict | None = None) -> None:
    decision = decision or publishing.decide(vir, gate_list)
    ev = vir.get("evidence") or {}
    out = [f"# Pre-publish evaluation: video {vir.get('video_id')}", "",
           f"## Publishing decision: **{decision['status']}**", ""]
    out += [f"- {_cell(r)}" for r in decision["reasons"]] or ["- Every mandatory gate passed and you approved this exact version."]
    out += ["", "## A. Overall", "", "| | |", "|---|---|",
            f"| Virality Score | **{vir.get('score', 0):.0f}/100**: {vir.get('band', '')} (a prediction, not a promise of views) |",
            f"| Evaluation | {vir.get('status')} ({vir.get('runs', 0)} of {vir.get('judge_runs', '?')} judge runs; "
            f"{'on the render' if vir.get('rendered') else 'before the render: preliminary'}) |",
            f"| Evaluated | {vir.get('evaluated_at')} |", f"| Render | {vir.get('render_id') or 'not rendered'} |",
            f"| Checklist version | {vir.get('checklist_version')} |", f"| Frames | {vir.get('frame_note', '')} |", ""]
    out += [f"- Evaluation error: {_cell(e)}" for e in vir.get("errors", [])]
    out += ["", "## B. Categories", "", "| Category | Fixed by | Points | Applicable | Passed | Failed | N/A | Not scored |",
            "|---|---|---|---|---|---|---|---|"]
    out += [f"| {c['cat']}. {c['name']} | {c.get('fixed_by', '')} | {c['points']:g} / {c['max']} | {c.get('applicable', '')} | "
            f"{c.get('passed', '')} | {c.get('failed', '')} | {c.get('na', '')} | {c.get('not_scored', '')} |" for c in vir.get("categories", [])]
    out += ["", "## C. Items", "", "| ID | Item | Verdict | Agreement | Reason | Fix |", "|---|---|---|---|---|---|"]
    out += [f"| {i['id']} | {_cell(i['text'])} | {i['status']}{' (critical)' if i.get('critical') else ''} | "
            f"{_agree(i)} | "
            f"{_cell(i.get('reason', ''))[:220]} | {_cell(i.get('fix', ''))[:220]} |" for i in vir.get("items", [])]
    out += ["", "## D. Mandatory gates", "", "| Gate | Status | Evidence | Required action |", "|---|---|---|---|"]
    out += [f"| **{g['id']}**: {_cell(g['gate'])} | {g['status']} | {_cell(g.get('evidence', ''))} | {_cell(g.get('action', ''))} |"
            for g in gate_list]
    claims = next((g.get("claims") for g in gate_list if g.get("claims")), None)
    out += ["", "## E. Fact check", ""]
    if claims:
        out += ["| Where | Claim | Source | Status | Evidence | Correction |", "|---|---|---|---|---|---|"]
        out += [f"| {_cell(c['where'])} | {_cell(c['claim'])} | {_cell(c['source_url'])} | {c['status']} | "
                f"{_cell(c['excerpt'])[:160]} | {_cell(c['fix'])} |" for c in claims]
    else:
        out.append("- No claims checked (see the facts gate).")
    assets_rows = next((g.get("assets") for g in gate_list if g.get("assets")), None)
    if assets_rows:
        out += ["", "### Licences", "", "| Asset | Kind | Provider | Licence | Status | Why |", "|---|---|---|---|---|---|"]
        out += [f"| {_cell(r['asset_id'])} | {r.get('kind', '')} | {_cell(r.get('provider', ''))} | {_cell(r.get('license', ''))} | "
                f"{r['status']} | {_cell(r.get('why', ''))} |" for r in assets_rows]
    out += ["", "## F. Technical quality (measured from final.mp4)", ""]
    a, p, s, c = ev.get("audio"), ev.get("picture"), ev.get("speech"), ev.get("captions")
    if a:
        out += [f"- Loudness {a['integrated_lufs']:.1f} LUFS (target {a['target_lufs']}), true peak {a['true_peak_dbtp']} dBTP, "
                f"narration {a['narration_lufs']} LUFS, music {a['narration_over_music_db'] if a.get('narration_over_music_db') is not None else 'none'} dB under (estimate)",
                f"- Silences: {len(a['silences'])}; unplanned: " + (", ".join(f"{g['start']:.1f}-{g['end']:.1f} s" for g in a["gaps"]) or "none")]
    if p:
        out += ["- Black frames: " + (", ".join(f"{b['start']:.1f}-{b['end']:.1f} s{' (fade)' if b['intended'] else ' UNEXPECTED'}" for b in p["black"]) or "none"),
                "- Frozen frames: " + (", ".join(f"{f['start']:.1f}-{f['end']:.1f} s ({f['why']})" for f in p["freeze"]) or "none"),
                f"- Scene changes: {p.get('scene_changes', 0)}"]
    if s:
        out += [f"- Narration vs script: {len(s['missing'])} line(s) not heard, {len(s['uncertain'])} uncertain (recognition), "
                f"{len(s['timing'])} off timing; repeated: {s['repeated'][:3] or 'none'}; unexpected: {s['unexpected'][:120] or 'none'}"]
    if c:
        out += [f"- Captions: {c['cues']} cues; " + ("; ".join(c["problems"]) or "match the speech and in sync")]
    out += [f"- Not measured: {x}" for x in ev.get("not_measured", [])]
    out += ["", "## G. Packaging", ""]
    pack_cat = category(vir, "packaging")
    out += [f"- {_cell(i['id'])} {i['status']}: {_cell(i.get('reason', ''))[:160]}" for i in vir.get("items", [])
            if pack_cat and i.get("cat") == pack_cat["cat"]]
    out += ["", "## Summary", "", vir.get("summary", ""), "", "## Rounds", ""] + [f"- {r}" for r in rounds]
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- rescoring an existing render

def rescore(cfg: Config, db, llm: LLM, video_id: int) -> Path:
    """Evaluate a video already rendered. Checks the records first and refuses (with the reason) rather than guess;
    never changes the video's status or grants approval. Keeps earlier evaluations in metadata.virality_history."""
    from . import render
    v = db.get(video_id)
    if not v:
        raise ValueError(f"No video {video_id}")
    d = cfg.video_dir(video_id)
    problems = []
    if not (d / "final.mp4").exists():
        problems.append("final.mp4 is missing: render it first")
    if not v.get("script") or not v.get("timings") or not (v.get("timings") or {}).get("lines"):
        problems.append("the script or its voice timings are missing")
    meta = v.get("metadata") or {}
    if not meta.get("titles") or not meta.get("thumbnails"):
        problems.append("titles or thumbnails are missing")
    problems += publishing.chosen(meta)[2] if meta.get("titles") else []
    record = d / "_review" / "shots.json"
    if not record.exists():
        problems.append("_review/shots.json (what each shot used) is missing")
    if problems:
        raise ValueError(f"Can't rescore video {video_id}: " + "; ".join(problems))
    script = Script.model_validate(v["script"])
    shots = render.storyboard(script, v["timings"])
    rows = json.loads(record.read_text(encoding="utf-8"))
    if len(rows) != len(shots):
        raise ValueError(f"Can't rescore video {video_id}: the storyboard has {len(shots)} shots but the render recorded "
                         f"{len(rows)}; the script changed since the render, so render it again")
    for s, r in zip(shots, rows):
        if r.get("line") != s["line"]:
            raise ValueError(f"Can't rescore video {video_id}: shot {r.get('shot')} was line {r.get('line')}, now line {s['line']}")
        s["origin"], s["source_key"] = r.get("origin"), r.get("source") or ""
        if r.get("start") is not None:
            s["clip"] = {"start": r["start"]}
        elif r.get("still"):
            s["still"] = r["still"]
    quality = meta.get("checklist") or {"passed": False, "items": []}
    vir = score(cfg, llm, script, v, shots, meta, v.get("qa") or {"passed": False, "checks": []}, quality, d)
    gate_list = gates(cfg, llm, script, meta, v.get("qa") or {"passed": False, "checks": []}, quality, vir, shots, d, True, v)
    decision = publishing.decide(vir, gate_list)
    path = d / "virality.md"
    write_report(vir, gate_list, [f"Rescored {vir['evaluated_at']} with python -m ytauto virality (status unchanged)"], path, decision)
    history = (meta.get("virality_history") or []) + ([{k: meta["virality"].get(k) for k in ("evaluated_at", "score", "status", "render_id")}]
                                                       if meta.get("virality") else [])
    db.update(video_id, metadata=meta | {"virality": to_json(vir, gate_list), "virality_history": history[-20:]})
    db.note(video_id, f"rescored: virality {vir['score']:.0f}/100, {vir['status']}, decision {decision['status']}")
    return path


def to_json(vir: dict, gate_list: list[dict]) -> dict:
    return {**vir, "gates": gate_list}


def _fake_review(items: list[dict]) -> ViralityReview:
    """DRY_RUN only (llm.parse never uses it live): every item passes, so the dry run exercises the whole flow."""
    return ViralityReview(items=[ItemVerdict(id=i["id"], verdict="pass", reason="Dry run.", fix="") for i in items],
                          summary="Dry run: placeholder verdicts.")

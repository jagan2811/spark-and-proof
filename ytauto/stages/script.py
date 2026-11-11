"""Stage 2: write a script for an approved idea, and rewrite it from scorer feedback."""
from __future__ import annotations

import hashlib
import uuid
import difflib
import json
import re
from pathlib import Path

from .. import niche
from ..config import Config
from ..llm import LLM
from ..schemas import Brief, SectionRewrites, Script, ScriptLine, ScriptSection, VisualFixes

SCRIPT_RULES = """Script rules:
- The goal of every line: the viewer thinks "I need the next 30 seconds to find out what happens".
- sections[0] has the heading "The Spark": the first 15 seconds. Its first 5-10 seconds carry one surprising fact,
  intriguing question, unexpected discovery or bold statement that the whole video answers. Never a greeting, never
  "today we'll talk about", and never the whole story: hold the answer back.
- The last section has the heading "The Proof": answer the Spark question directly and show the evidence for it
  (who found what, how they know, how confident science is). Name the one or two key studies in passing ("a 2019
  study led by Craig McClain"); never read out a list of sources: the full list goes in the description. Don't
  repeat results the viewer already saw. End on the video's central takeaway, a callback to the Spark, so it is
  the last idea viewers hear before the outro: answer the main questions and leave one fascinating
  takeaway or thought-provoking question.
- Do not write a sign-off line; the channel's fixed outro is appended automatically.
- Tell it as a story with stakes, not a list of facts: a problem that seems impossible, the obvious answers failing
  one by one, then the reveal. Use real examples, unexpected connections and comparisons.
- Every 15-30 seconds give something new: a question, a surprising or little-known fact, a visual reveal, a twist.
  Reveal gradually: give enough to follow, then delay the answer. The middle must not go predictable or repetitive:
  keep bringing new discoveries and unanswered questions.
- Every curiosity hook gets a real payoff. No fake suspense, no misleading tease. If the honest answer is "nobody
  knows yet", say so: that is the payoff.
- One idea at a time: break hard concepts into small steps, and don't stack explanations. Keep it no longer than the
  story needs: cut anything that doesn't earn the viewer's next 30 seconds, even if the video runs shorter.
- Open loops: plant questions early and pay them off later ("Hold on to that number. It comes back."). End every
  section on a hook into the next ("It worked. But it created a problem nobody had planned for."), never a recap.
- Rhythm: mix short, punchy sentences ("It failed.") with longer explaining ones. Ask the viewer questions, use
  "you", and let a reveal land in a line of its own. Punctuation is the delivery: an em dash for a beat, a
  question mark for a rise, a full stop before a reveal. Ellipses at most once a minute.
- Write as if telling a friend something fascinating: plain words, concrete examples, no jargon, no long lectures.
  Suspense from real stakes, never exaggeration. No fear-bait.
- Every factual claim must come from a source listed in `sources` (publication + title + URL where known).
- Each line is one or two spoken sentences. `visual` is a short footage search query (3-6 words) for that line;
  `on_screen_text` is a number or 2-5 word label worth showing, or an empty string.
- When a line names a real species, vehicle, place, instrument or event, its `visual` names that subject literally,
  with its proper or scientific name ("Bathynomus giant isopod seafloor", "ROV Deep Discoverer"), never a stand-in
  ("woodlouse", "ants swarming"). Use a metaphor only for abstract ideas.
- Delivery, per line: `pace` is "slow" for reveals, key numbers and moments of weight, "fast" for build-up and
  quick lists, else "normal" (vary it; most lines are normal). `pause_after` is the silence after the line in
  seconds: 0.8-1.4 after a cliffhanger, a question to the viewer or before a reveal; 0.15-0.25 inside a quick
  run; 0.3 otherwise.
- `thumbnail_text` is 3-5 words. `title` is under 60 characters, curious but not misleading.
- `pronunciations`: every name, term or abbreviation the narrator could say wrongly, with a plain respelling."""


FLOW_STYLE = ("Cinematic, photorealistic, documentary look, shallow depth of field, slow smooth camera move. "
              "Colour palette: deep navy blue with warm yellow accents. Keep the lower-left of the frame darker and "
              "uncluttered. No text, no readable letters or numbers, no logos, no watermark, no faces.")


def _system(cfg: Config) -> str:
    """Who the channel is and every rule, all from config/niche.yaml (through niche.py), plus the script rules."""
    n = cfg.niche
    return (
        f"You write narration scripts for the faceless YouTube channel '{n['channel_name']}' ({n['channel_handle']}): "
        f"{n['tagline']}\n{niche.positioning_text(n)}\nAudience: {niche.audience_text(n)}\nTone: {niche.tone_text(n)}\n\n"
        f"{niche.storytelling_text(n)}\n\n{niche.evidence_text(n)}\n\n{niche.editorial_text(n)}\n\n"
        f"Packaging: {niche.packaging_text(n)}\n\n{SCRIPT_RULES}"
        + (f"\n\n{guide}" if (guide := niche.style_guide()) else "")
    )


def ensure_ids(script: Script) -> bool:
    """Gives every line without an id (or with a duplicate) a new one. True if anything changed."""
    seen, changed = set(), False
    for line in script.lines():
        if not line.id or line.id in seen:
            line.id, changed = uuid.uuid4().hex[:8], True
        seen.add(line.id)
    return changed


def carry_ids(old: Script, new: Script) -> Script:
    """A rewrite's lines inherit the ids of the lines they came from: the same narration first, then the most similar
    (60% or more), each old id used once. Lines that are really new get new ids. Ids the model returned are ignored."""
    ensure_ids(old)
    olds = [(l.narration.strip(), l.id) for l in old.lines()]
    new = new.model_copy(deep=True)
    for line in new.lines():
        line.id = ""
    used: set[str] = set()
    for line in new.lines():
        same = next((i for text, i in olds if text == line.narration.strip() and i not in used), None)
        if same:
            line.id = same
            used.add(same)
    for line in new.lines():
        if line.id:
            continue
        best, at = 0.0, None
        for text, i in olds:
            if i in used:
                continue
            m = difflib.SequenceMatcher(None, line.narration, text)
            if m.real_quick_ratio() > best and m.quick_ratio() > best and (r := m.ratio()) > best:
                best, at = r, i
        if at and best >= 0.6:
            line.id = at
            used.add(at)
    ensure_ids(new)
    return new


def _with_outro(cfg: Config, script: Script) -> Script:
    """Ends every script with the channel's fixed outro line (idempotent across rewrites)."""
    outro = cfg.niche["signature_outro"]
    last = script.sections[-1].lines
    if not last or last[-1].narration != outro:
        last.append(ScriptLine(narration=outro, visual="spark of light in darkness", on_screen_text="Subscribe for more",
                               pace="slow", pause_after=0.3))
    return script


def _target_words(cfg: Config) -> int:
    return niche.word_targets(cfg)["target"]


def write(cfg: Config, llm: LLM, video: dict, brief: Brief | None = None, lessons: str = "", research: str = "",
          earlier: list[str] = ()) -> Script:
    """The full script. With an approved brief, it follows the chosen concept, hook and outline and uses only the
    brief's claims; `research` is the video's checked web research (wording and detail for those claims);
    `lessons` are real results of earlier videos; `earlier` are earlier videos' opening lines, not to be echoed."""
    idea = video["idea"] or {}
    w = niche.word_targets(cfg)
    prompt = (
        f"Write the full script for this video. Target length: about {w['target']} spoken words "
        f"({cfg.niche['format']['target_minutes']} minutes at {w['wpm']:g} words a minute; {w['min']}-{w['max']} is fine). "
        f"The Spark is about {w['hook_target']} words ({cfg.niche['format']['hook_target_seconds']} seconds), at most "
        f"{w['hook_max']}.\n\n"
        f"Central question: {idea.get('central_question') or video['title']}\n"
        f"Pillar: {video['pillar']} - {cfg.niche['pillars'][video['pillar']]['brief']}\n"
        f"Working title: {video['title']}\nPremise: {video['premise']}\n"
        f"Why it should perform: {idea.get('why_it_will_perform', '')}\n"
        f"Research signals it is based on:\n{json.dumps(idea.get('signals', []), indent=1)}"
        + (_brief_text(brief) if brief else "")
        + (f"\n\nThe checked research behind those claims (exact wording, numbers and context; quotes marked NOT found on "
           f"their page are unverified):\n{research[:12000]}" if research else "")
        + ("\n\nOpenings of earlier videos on this channel. Don't reuse their shape, rhythm or trick:\n"
           + "\n".join(f"- {o}" for o in earlier) if earlier else "")
        + (f"\n\n{lessons}" if lessons else "")
        + (f"\n\nThe title is chosen: \"{locked}\". Use it exactly, and make sure the script delivers what it promises."
           if (locked := locked_title(video)) else "")
    )
    script = lock_title(video, _with_outro(cfg, llm.parse(system=_system(cfg), prompt=prompt, schema=Script,
                                                        effort=cfg.settings["llm"]["writer_effort"], fake=lambda: _fake_script(video))))
    ensure_ids(script)
    return script


def locked_title(video: dict) -> str:
    """The title you chose for this video (python -m ytauto title <id> "..."), or "" when none is locked."""
    return ((video.get("idea") or {}).get("chosen_title") or "").strip()


def lock_title(video: dict, script: Script) -> Script:
    """Keeps a chosen title through every rewrite."""
    locked = locked_title(video)
    return script.model_copy(update={"title": locked}) if locked and script.title != locked else script


def _brief_text(brief: Brief) -> str:
    c, h = brief.concepts[brief.chosen_concept], brief.hooks[brief.chosen_hook]
    claims = "\n".join(f"[{x.id}] ({x.status}; {x.evidence_level or 'level not given'}"
                       + ("; PREPRINT, not yet peer-reviewed" if x.source_type == "preprint" else "") + f") {x.text} | {x.source}"
                       + (f" | limits: {x.limitations}" if x.limitations else "") for x in brief.claims)
    beats = "\n".join(f"{n}. {b.heading} ({b.purpose}): {b.summary} | claims {b.claim_ids}"
                      + (f" | opens: {b.open_loop}" if b.open_loop else "") + (f" | pays off: {b.payoff}" if b.payoff else "")
                      for n, b in enumerate(brief.outline, 1))
    return ("\n\nAPPROVED BRIEF. Follow it.\n"
            f"Story concept: {c.name}: {c.summary}\nOpening hook (use it): {h.text}\nOutline, one section per beat:\n{beats}\n"
            "Claims you may use: word each one for its evidence level (an established fact plainly, a preliminary finding "
            "as an early result, a hypothesis as a hypothesis, speculation as one possible future), say aloud when a "
            "source is a preprint, keep the limitations, and leave out needs_human claims. Use no other facts.\n"
            f"{claims}")


def revise_sections(cfg: Config, llm: LLM, script: Script, fixes: list[str]) -> Script:
    """Rewrites only the sections the fixes point at (by line number or heading); every other section stays word for
    word, so a rewrite can't break what already works. With nothing to point at, falls back to improve()."""
    starts, n = [], 0
    for s in script.sections:
        starts.append(n)
        n += len(s.lines)
    hit = set()
    for f in fixes:
        for m in re.finditer(r"\blines? (\d+)(?:\s*(?:-|to|and)\s*(\d+))?", f, re.I):
            for i in range(int(m[1]), min(int(m[2] or m[1]), n - 1) + 1):
                hit.add(max(k for k, st in enumerate(starts) if st <= i))
        hit |= {k for k, s in enumerate(script.sections) if s.heading.lower() in f.lower()}
    if not hit or len(hit) == len(script.sections):
        return improve(cfg, llm, script, fixes)
    names = [script.sections[k].heading for k in sorted(hit)]
    prompt = (f"Rewrite only these sections: {names}. Apply the fixes that concern them and keep their headings. Keep "
              "every verified fact, number and source and the original meaning; change no other section. Return just "
              "the rewritten sections.\n\nFixes:\n" + "\n".join(f"- {f}" for f in fixes)
              + "\n\nWhole script, for context (line numbers count from 0):\n" + script.model_dump_json(indent=1))
    result = llm.parse(system=_system(cfg), prompt=prompt, schema=SectionRewrites, effort=cfg.settings["llm"]["writer_effort"],
                       fake=lambda: SectionRewrites(sections=[_fake_improve(script).sections[k] for k in sorted(hit)]))
    new = {s.heading: s for s in result.sections if s.lines}
    sections = [new.get(s.heading, s) if k in hit else s for k, s in enumerate(script.sections)]
    return carry_ids(script, _with_outro(cfg, script.model_copy(update={"sections": sections})))


def improve(cfg: Config, llm: LLM, script: Script, fixes: list[str]) -> Script:
    """Targeted rewrite: fix only what the scorer flagged, keep everything that works."""
    prompt = (
        "Revise this script. Apply every fix below. Change only what the fixes require; keep strong lines, "
        "facts and sources as they are. Return the complete revised script.\n\n"
        "Fixes, weakest criteria first:\n" + "\n".join(f"- {f}" for f in fixes)
        + "\n\nCurrent script:\n" + script.model_dump_json(indent=1)
    )
    return carry_ids(script, _with_outro(cfg, llm.parse(system=_system(cfg), prompt=prompt, schema=Script,
                                      effort=cfg.settings["llm"]["writer_effort"], fake=lambda: _fake_improve(script))))


def dramatize(cfg: Config, llm: LLM, script: Script) -> Script:
    """Performance pass: the same story, retold for suspense and spoken rhythm, with delivery marks per line."""
    words = len(script.narration().split())
    prompt = (
        "Rewrite this script's narration as gripping documentary storytelling, in the style of the best "
        "engineering-mystery channels: real stakes up front, a question the viewer needs answered, the obvious "
        "answers failing one by one, open loops planted early and paid off late, something new every 15-30 seconds, "
        "and every section ending on a "
        "hook into the next. Vary the rhythm: short punchy lines, then longer explaining ones; let each reveal "
        "land in a line of its own. Set `pace` and `pause_after` on every line.\n"
        "Keep: every fact, number and source; the section headings and their order ('The Spark' first, "
        "'The Proof' last); the meaning of each section; the visuals and on-screen labels (split or adjust them "
        f"when you split a line). Length: about {round(words * 0.97)} spoken words (now {words}); the Spark stays "
        f"at most {niche.word_targets(cfg)['hook_max']} words. Return the complete script.\n\n"
        "Script:\n" + script.model_dump_json(indent=1))
    return carry_ids(script, _with_outro(cfg, llm.parse(system=_system(cfg), prompt=prompt, schema=Script,
                                      effort=cfg.settings["llm"]["writer_effort"], fake=lambda: script.model_copy(deep=True))))


def revisualize(cfg: Config, llm: LLM, script: Script, lines: list[int]) -> int:
    """New visual notes for lines stock footage couldn't cover ("valve cutaway animation"), written from the
    narration so the footage still fits. Only `visual` changes; narration, delivery and labels stay. Returns
    how many lines changed."""
    all_lines = script.lines()
    prompt = (
        "The stock video library had no usable footage for these lines' visual "
        "notes. For each line, write a new visual note: 3-6 words naming a real, filmable subject or scene that fits "
        "what the narration says. If the narration names a real species, vehicle, place or instrument, name it "
        "literally if stock video could show it; otherwise a "
        "related object, place, process or a clear real-world metaphor that stock footage shows. No diagrams, "
        "animation, cutaways or text. Keep it different from the old note.\n\n"
        + "\n".join(f"Line {i}: narration \"{all_lines[i].narration}\" | old visual note: {all_lines[i].visual}" for i in lines))
    result = llm.parse(system="You plan stock footage for an educational science channel.", prompt=prompt,
                       schema=VisualFixes, effort=cfg.settings["llm"]["judge_effort"], fake=lambda: VisualFixes(fixes=[]))
    changed = 0
    for f in result.fixes:
        if f.line in lines and f.visual.strip() and f.visual.strip() != all_lines[f.line].visual:
            all_lines[f.line].visual = f.visual.strip()   # lines() returns the script's own line objects
            changed += 1
    return changed


def literal_visuals(cfg: Config, llm: LLM, script: Script) -> int:
    """Replaces stand-in visual notes ("woodlouse" for a giant isopod) on lines that name a real, filmable subject
    with that subject's literal name. Returns how many lines changed."""
    all_lines = script.lines()
    prompt = (
        "Below are a script's lines with their footage search notes. Find the lines whose narration names a real, "
        "specific species, vehicle, place, instrument or event, but whose visual note shows a stand-in or a "
        "metaphor instead (e.g. narration 'Giant isopods. Bathynomus giganteus.' with note 'woodlouse crawling on "
        "bark'). For those lines only, write a 3-6 word note naming the real subject literally, using its "
        "scientific or proper name ('Bathynomus giganteus deep sea'); research photos and ROV footage of such "
        "subjects are on Wikimedia Commons and NASA. Leave every other line out.\n\n"
        + "\n".join(f"Line {i}: narration \"{l.narration}\" | visual note: {l.visual}" for i, l in enumerate(all_lines)))
    result = llm.parse(system="You plan footage for an educational science channel.", prompt=prompt,
                       schema=VisualFixes, effort=cfg.settings["llm"]["judge_effort"], fake=lambda: VisualFixes(fixes=[]))
    changed = 0
    for f in result.fixes:
        if 0 <= f.line < len(all_lines) and f.visual.strip() and f.visual.strip() != all_lines[f.line].visual:
            all_lines[f.line].visual = f.visual.strip()
            changed += 1
    return changed


def flow_requests(cfg: Config, llm: LLM, script: Script, lines: list[int], out: Path) -> None:
    """Writes a Google Flow prompt for each line with no relevant stock clip, named as make_shots expects."""
    all_lines = script.lines()
    prompt = (
        "Stock video has nothing relevant for these lines. For each, write a text-to-video prompt, 2-3 sentences: one "
        "filmable scene that shows what the narration says, with one slow camera move. Never show text, logos or faces. "
        "Don't invent facts or show a specific real person. Put the prompt in `visual`.\n\n"
        + "\n".join(f"Line {i}: {all_lines[i].narration}" for i in lines))
    result = llm.parse(system="You write video generation prompts for an educational science channel.", prompt=prompt,
                       schema=VisualFixes, effort=cfg.settings["llm"]["judge_effort"], fake=lambda: VisualFixes(fixes=[]))
    prompts = {f.line: f.visual.strip() for f in result.fixes}
    doc = [f"# Clips to make in Google Flow: {len(lines)}\n",
           "Veo 3.1 Lite, 16:9, 8 seconds. Save each clip in this folder under its name.\n"]
    for i in lines:
        doc += [f"## line_{i:03d}.mp4\n", f"Narration: {all_lines[i].narration}\n",
                f"```text\n{prompts.get(i) or all_lines[i].visual} {FLOW_STYLE}\n```\n"]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(doc), encoding="utf-8")
    # Every prompt is kept (NEEDED.md is rewritten per request), so a made clip is reviewed against what it was made
    # to show, not against the line's stock-search note.
    store = out.parent / "prompts.json"
    known = json.loads(store.read_text(encoding="utf-8")) if store.exists() else {}
    known.update({f"line_{i:03d}": prompts.get(i) or all_lines[i].visual for i in lines})
    store.write_text(json.dumps(known, indent=1, ensure_ascii=False), encoding="utf-8")


def spoken(text: str, pronunciations) -> str:
    """The narration as the voice should say it: each listed term replaced by its respelling (whole words, any case)."""
    for p in pronunciations or []:
        if p.term.strip() and p.say.strip():
            text = re.sub(rf"(?<![\w-]){re.escape(p.term.strip())}(?![\w-])", p.say.strip(), text, flags=re.I)
    return text


def voice_hash(script: Script) -> str:
    """What the voiceover depends on (words, delivery, pronunciations): a change of visual notes doesn't need a new
    recording."""
    rows = [[l.narration, l.pace, l.pause_after] for l in script.lines()]
    if script.pronunciations:   # only when there are any, so scripts recorded before this keep their hash
        rows.append([[p.term, p.say] for p in script.pronunciations])
    spoken = json.dumps(rows)
    return hashlib.sha256(spoken.encode()).hexdigest()[:16]


def _fake_script(video: dict) -> Script:
    def line(text: str, visual: str, label: str = "") -> ScriptLine:
        return ScriptLine(narration=text, visual=visual, on_screen_text=label)

    return Script(
        title=video["title"][:60],
        thumbnail_text="It Already Happened",
        sources=[f"Dry-run Journal, \"Test study {n}\", https://doi.org/10.5555/dryrun.{n}" for n in (1, 2, 3)],
        sections=[
            ScriptSection(heading="The Spark", lines=[
                line("A lab just did something most scientists said was decades away.", "laboratory scientist microscope"),
                line("And almost nobody noticed what it means for you.", "city crowd walking", "What changed?"),
            ]),
            ScriptSection(heading="What happened", lines=[
                line("Here is the experiment, step by step, in plain words.", "computer chip closeup"),
                line("The key number is this one.", "data center servers", "1,000x faster"),
            ]),
            ScriptSection(heading="The Proof", lines=[
                line("So what does this change in the next five years?", "futuristic city skyline"),
                line("That is the question we started with, and now we can answer it.", "sunrise over earth"),
            ]),
        ],
    )


def _fake_improve(script: Script) -> Script:
    s = script.model_copy(deep=True)
    hook = s.sections[0].lines[0]
    hook.narration = hook.narration.rstrip(".") + " (revised)."
    return s

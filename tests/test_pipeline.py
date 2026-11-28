"""Offline tests: unit checks plus one full dry run from idea to scheduled upload (needs ffmpeg)."""
from __future__ import annotations

import json
import re
from pathlib import Path
import shutil

import pytest

from ytauto import approvals, pipeline
from ytauto.config import get_config
from ytauto.db import DB, Status
from ytauto.llm import LLM
from ytauto.schemas import CriterionScore, ScoreCard
from ytauto.stages import captions, ideas, scorer, voice


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    monkeypatch.setenv("YTAUTO_DB", str(tmp_path / "test.sqlite"))
    monkeypatch.setenv("YTAUTO_MEDIA", str(tmp_path / "media"))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setenv("YTAUTO_LESSONS", str(tmp_path / "LESSONS.md"))   # never the real docs/LESSONS.md
    # Research page checks resolve host names; tests never touch DNS: every name resolves to one public address.
    monkeypatch.setattr("ytauto.stages.research._addresses", lambda host: ["93.184.215.14"])
    get_config.cache_clear()
    cfg = get_config()
    cfg.settings["scoring"]["blocking_rules"] = []   # dry-run scripts are far shorter than a real video
    yield cfg, DB(cfg.db_path), LLM(cfg)
    get_config.cache_clear()


def test_score_total_is_script_quality_only_and_bounded(env):
    cfg, _, _ = env

    def card(score):
        return ScoreCard(summary="", scores=[CriterionScore(criterion=c, score=score, weakest_line="", fix="")
                                             for c in scorer.llm_criteria(cfg)])
    assert scorer.total(cfg, card(10)) == 100
    assert scorer.total(cfg, card(7)) == 70
    assert scorer.total(cfg, card(14)) == 100 and scorer.total(cfg, card(-3)) == 0   # clamped to 0-10 per criterion
    partial = ScoreCard(summary="", scores=card(10).scores[:1])
    assert scorer.total(cfg, partial) == cfg.rubric["criteria"][partial.scores[0].criterion]["weight"]


def test_chars_to_words():
    words = voice._chars_to_words(list("Hi there"), [0, .1, .2, .3, .4, .5, .6, .7], [.1, .2, .3, .4, .5, .6, .7, .8])
    assert [w["w"] for w in words] == ["Hi", "there"]
    assert words[1]["start"] == .3 and words[1]["end"] == .8


def test_kokoro_word_spread_fills_the_line_in_order():
    words = voice._spread_words("Why does GPS need Einstein?", 2.0, 4.0)
    assert [w["w"] for w in words] == ["Why", "does", "GPS", "need", "Einstein?"]
    assert words[0]["start"] == 2.0 and words[-1]["end"] <= 4.0
    assert all(a["end"] <= b["start"] for a, b in zip(words, words[1:]))
    assert words[-1]["end"] - words[-1]["start"] > words[0]["end"] - words[0]["start"]   # longer word, longer time


def test_srt_never_crosses_a_line(tmp_path):
    timings = {"words": [{"w": f"w{i}", "start": i * .4, "end": i * .4 + .35} for i in range(10)],
               "lines": [{"index": 0, "section": 0, "start": 0, "end": 1.95}, {"index": 1, "section": 0, "start": 2.0, "end": 3.95}],
               "duration": 4.0}
    n = captions.write_srt(timings, tmp_path / "c.srt")
    text = (tmp_path / "c.srt").read_text()
    assert n >= 3 and "w4 w5" not in text   # w4 ends line 0, w5 starts line 1


def test_claude_code_provider_parses_structured_output(env, monkeypatch, tmp_path):
    """The CLI path: hides API keys from the child process and validates the structured output."""
    import subprocess
    from ytauto import llm as llm_mod
    from ytauto.schemas import VideoMetadata

    cfg, _, _ = env
    fake_cli = tmp_path / "claude.exe"
    fake_cli.write_text("")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "should-not-leak")
    seen = {}

    def fake_run(args, **kw):
        seen["args"], seen["env"], seen["input"] = args, kw["env"], kw["input"]
        out = {"type": "result", "is_error": False, "result": "",
               "structured_output": {"titles": ["T"], "description": "D", "tags": ["x"], "thumbnail_texts": ["Y"]}}
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps(out), stderr="")

    monkeypatch.setattr(llm_mod.subprocess, "run", fake_run)
    client = llm_mod.LLM.__new__(llm_mod.LLM)
    client.cfg, client.model, client.provider, client.client, client.cli = cfg, "claude-opus-5-5", "claude_code", None, str(fake_cli)
    result = client._parse_cli("system", "the prompt", VideoMetadata, "medium")
    assert result.titles == ["T"]
    assert "ANTHROPIC_API_KEY" not in seen["env"]
    assert seen["input"] == "the prompt" and "--json-schema" in seen["args"] and "--tools" in seen["args"]
    assert seen["args"][seen["args"].index("--tools") + 1] == ""   # no tools for a plain prompt

    frame = tmp_path / "frame.jpg"
    frame.write_bytes(b"jpeg")
    seen_files = {}
    def with_image(args, **kw):
        seen_files["files"] = sorted(p.name for p in Path(kw["cwd"]).iterdir())
        return fake_run(args, **kw)
    monkeypatch.setattr(llm_mod.subprocess, "run", with_image)
    client._parse_cli("system", "review these", VideoMetadata, "medium", [frame])
    assert seen_files["files"] == ["image_00.jpg"] and "image_00.jpg" in seen["input"]
    assert seen["args"][seen["args"].index("--tools") + 1] == "Read"   # only Read, only to open the images

    def logged_out(args, **kw):
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps({"is_error": True, "result": "Not logged in · Please run /login"}), stderr="")

    monkeypatch.setattr(llm_mod.subprocess, "run", logged_out)
    with pytest.raises(llm_mod.LLMError, match="/login"):
        client._parse_cli("system", "p", VideoMetadata, "medium")


def test_stock_ranking_drops_off_topic_and_green_screen():
    from ytauto.stages.assets import ranked
    items = [{"id": 1, "text": "lipstick, beauty, close up"},
             {"id": 2, "text": "smartphone, map, green screen"},
             {"id": 3, "text": "clocks, watch, time"},
             {"id": 4, "text": "clock, ticking, gears, clockwork"}]
    assert [i["id"] for i in ranked("clock ticking close up", items)] == [4, 3]   # best match first
    assert [i["id"] for i in ranked("smartphone map navigation", items)] == []
    fire = [{"id": 1, "text": "fire, embers, campfire, red"},
            {"id": 2, "text": "fish tank, aquarium, water"},
            {"id": 3, "text": "water tank, storage, roof, red"}]
    assert ranked("pumps plant room", [{"text": "flower, plant, leaves"}]) == []   # half the words, not just one
    assert [i["id"] for i in ranked("red fire water tank", fire, must="tank")] == [3, 2]   # the subject must match
    assert [i["id"] for i in ranked("fire sprinkler", fire, must="sprinkler")] == []   # a campfire is not a sprinkler


def test_search_plan_maps_visuals_even_if_reordered(env):
    from ytauto.schemas import StockSearch, StockSearchPlan
    from ytauto.stages.assets import search_plan

    cfg, _, _ = env

    class StubLLM:
        def parse(self, **kw):
            return StockSearchPlan(searches=[StockSearch(visual="Red Fire Sprinkler Pipes", query="fire sprinkler", alt="sprinkler", must="sprinkler"),
                                             StockSearch(visual="pumps in plant room", query="water pump", alt="pump", must="pump")])

    plan = search_plan(cfg, StubLLM(), ["pumps in plant room", "red fire sprinkler pipes", "valve cutaway"])
    assert plan["pumps in plant room"].must == "pump" and plan["red fire sprinkler pipes"].query == "fire sprinkler"
    assert plan["valve cutaway"].query == "valve cutaway"   # missed by the plan: search the note itself


def test_clip_review_keeps_only_approved_results(env):
    from ytauto.schemas import ClipReview, ClipReviews, StockSearch
    from ytauto.stages.assets import review_candidates

    cfg, _, _ = env
    results = {"videos": [{"id": 1, "text": "fish tank, aquarium, water"}, {"id": 2, "text": "water tank, roof, storage"}],
               "photos": [{"page": "p/9", "text": "water tank, roof"}]}

    class Source:
        def _search(self, kind, query):
            return results[kind]

    class StubLLM:
        def parse(self, prompt, **kw):
            assert "1. fish tank" in prompt and "3. water tank, roof" in prompt
            return ClipReviews(reviews=[ClipReview(visual="ROOF TANK", keep=[2, 3, 7])])   # 7 is out of range

    plan = {"roof tank": StockSearch(visual="roof tank", query="water tank", alt="tank", must="tank"),
            "nothing": StockSearch(visual="nothing", query="zzz", alt="zzz", must="")}
    assert review_candidates(cfg, StubLLM(), Source(), plan) == {"roof tank": {"2", "p/9"}}


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_content_crop_only_removes_symmetric_bars(tmp_path):
    from ytauto.media_tools import ffmpeg
    from ytauto.stages.assets import content_crop
    boxed, dark_top = str(tmp_path / "boxed.mp4"), str(tmp_path / "top.mp4")
    ffmpeg("-f", "lavfi", "-i", "testsrc=size=960x720:rate=25:duration=2", "-vf", "pad=1280:720:160:0", boxed)
    ffmpeg("-f", "lavfi", "-i", "testsrc=size=1280x500:rate=25:duration=2", "-vf", "pad=1280:720:0:220", dark_top)
    assert content_crop(boxed, 0, 2) == "crop=960:720:160:0"
    assert content_crop(dark_top, 0, 2) is None   # a dark sky is not a bar
    boxed_dark_floor = str(tmp_path / "floor.mp4")   # side bars plus a dark strip at the bottom only
    ffmpeg("-f", "lavfi", "-i", "testsrc=size=960x620:rate=25:duration=2", "-vf", "pad=1280:720:160:0", boxed_dark_floor)
    assert content_crop(boxed_dark_floor, 0, 2) == "crop=960:720:160:0"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_chroma_key_clips_are_detected(tmp_path):
    from ytauto.media_tools import ffmpeg
    from ytauto.stages.assets import is_chroma_key
    green, normal = str(tmp_path / "g.mp4"), str(tmp_path / "n.mp4")
    ffmpeg("-f", "lavfi", "-i", "color=c=0x00FF00:size=640x360:duration=1", "-vf", "drawbox=x=200:y=80:w=200:h=200:c=black:t=fill", green)
    ffmpeg("-f", "lavfi", "-i", "testsrc=size=640x360:rate=25:duration=1", normal)
    assert is_chroma_key(green, 0.2) and not is_chroma_key(normal, 0.2)


STOCK_FAKES = {   # one search hit per provider, in its real API shape; a 720p and a 4K rendition each
    "pixabay": ("https://pixabay.com/videos/id-7/", lambda q: {"hits": [] if q != "satellite" else [
        {"id": 7, "duration": 4, "pageURL": "https://pixabay.com/videos/id-7/", "user": "Ann", "tags": "satellite, space",
         "videos": {"large": {"url": "unused", "width": 3840, "height": 2160},
                    "medium": {"url": "unused", "width": 1280, "height": 720},
                    "small": {"url": "unused", "width": 960, "height": 540},
                    "tiny": {"url": "", "width": 0, "height": 0}}}]}),
    "pexels": ("https://www.pexels.com/video/satellite-in-orbit-7/", lambda q: {"videos": [] if q != "satellite" else [
        {"id": 7, "duration": 4, "url": "https://www.pexels.com/video/satellite-in-orbit-7/", "user": {"name": "Ann"},
         "video_files": [{"file_type": "video/mp4", "width": 1280, "height": 720, "link": "unused"},
                         {"file_type": "video/mp4", "width": 3840, "height": 2160, "link": "unused"}]}]}),
}


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
@pytest.mark.parametrize("provider", sorted(STOCK_FAKES))
def test_stock_clips_render_with_cards(env, monkeypatch, tmp_path, provider):
    """Live-mode visuals with a faked stock API: a clip shot and a card fallback render into one timeline."""
    import dataclasses
    from ytauto.media_tools import duration, ffmpeg
    from ytauto.stages import assets, render

    cfg, _, _ = env
    cfg = dataclasses.replace(cfg, dry_run=False)
    cfg.settings["assets"].update(provider=provider, prefer="video")
    source_cls = assets.SOURCES[provider]
    monkeypatch.setenv(source_cls.key_env, "test")
    stock = cfg.media_dir / "_stock"
    stock.mkdir(parents=True)
    ffmpeg("-f", "lavfi", "-i", "testsrc=size=1280x720:rate=25:duration=4", str(stock / f"{provider}_7_720.mp4"))
    page, videos = STOCK_FAKES[provider]
    calls = []

    class Resp:
        status_code, headers = 200, {}

        def __init__(self, data):
            self.data = data

        def json(self):
            return self.data

        def raise_for_status(self):
            pass

    def fake_get(url, params=None, **kw):
        calls.append(url)
        if "videos" in url:
            return Resp(videos(params.get("q") or params.get("query")))
        return Resp({"hits": [], "photos": []})

    monkeypatch.setattr(assets.requests, "get", fake_get)
    d = tmp_path / "v"
    d.mkdir()
    shots = [{"visual": "satellite", "variant": 0, "label": "20,200 km", "duration": 2.0},
             {"visual": "nothing matches", "variant": 0, "label": "", "duration": 1.5}]
    credits = assets.make_shots(cfg, shots, d)
    assert credits == [f"Video by Ann on {source_cls.name}: {page}"]
    assert shots[0]["clip"]["path"].endswith(f"{provider}_7_720.mp4") and "clip" not in shots[1]   # 720p, not 4K
    assert (d / "shot_000.jpg").exists() and (d / "label_000.png").exists() and (d / "shot_001.jpg").exists()

    n = len(calls)
    source_cls(stock, 1080)._search("videos", "Satellite ")   # cached on disk: no new request
    assert len(calls) == n

    ffmpeg("-f", "lavfi", "-i", "sine=frequency=220:duration=3.5", str(d / "voice.mp3"))
    (d / "captions.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
    final = render.render(cfg, shots, d)
    assert abs(duration(final) - 3.5) < 0.2


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_full_dry_run(env):
    cfg, db, llm = env
    cfg.settings["scoring"]["script_threshold"] = 72   # above the fake first draft's 69, so the rewrite loop runs
    ids = ideas.propose(cfg, db, llm)
    assert ids, "dry run should propose ideas"
    vid = ids[0]
    approvals.approve(db, vid)                       # checkpoint 1
    pipeline.run_once(cfg, db, llm, log=print)
    assert db.get(vid)["status"] == Status.BRIEF_READY
    assert (cfg.video_dir(vid) / "brief.md").exists() and (cfg.video_dir(vid) / "brief.json").exists()
    approvals.approve(db, vid)                       # the brief: research, concept, hook, outline
    pipeline.run_once(cfg, db, llm, log=print)
    v = db.get(vid)
    assert v["status"] == Status.SCRIPT_READY, v["status"]
    assert (cfg.video_dir(vid) / "script_review.md").exists() and (cfg.video_dir(vid) / "_review" / "script_log.jsonl").exists()
    versions = db.conn.execute("SELECT COUNT(*) FROM script_versions WHERE video_id = ?", (vid,)).fetchone()[0]
    assert versions >= 2, "the improve loop should have run at least once"

    approvals.approve(db, vid)                       # checkpoint 2
    pipeline.run_once(cfg, db, llm, log=print)
    v = db.get(vid)
    assert v["status"] == Status.READY_FOR_REVIEW, json.dumps(v["qa"], indent=1)
    d = cfg.video_dir(vid)
    for name in ("final.mp4", "captions.srt", "voice.mp3", "thumb_1.jpg"):
        assert (d / name).exists(), name
    # every item of docs/QUALITY_CHECKLIST.md was checked and reported
    import re
    from ytauto.config import ROOT
    doc_ids = re.findall(r"^\| (\w\d) \|", (ROOT / "docs" / "QUALITY_CHECKLIST.md").read_text(encoding="utf-8"), re.M)
    assert [i["id"] for i in v["metadata"]["checklist"]["items"]] == doc_ids
    assert (d / "checklist.md").exists()

    approvals.approve(db, vid)                       # checkpoint 3
    pipeline.run_once(cfg, db, llm, log=print)
    v = db.get(vid)
    assert v["status"] == Status.SCHEDULED and v["youtube_id"].startswith("dryrun-")
    plan = json.loads((d / "upload_plan.json").read_text())
    assert plan["body"]["status"]["privacyStatus"] == "private" and plan["body"]["status"]["publishAt"]


def test_description_keeps_whole_source_lines_and_a_credit():
    from ytauto.stages.metadata import DESCRIPTION_LIMIT, assemble_description
    sources = [f"Source {i}: " + "x" * 300 for i in range(30)]   # ~9,000 characters of sources
    credits = [f"Video by U{i} on Pixabay: https://pixabay.com/videos/id-{i}/" for i in range(150)]
    text = assemble_description(["Summary", "Chapters\n0:00 Start"], sources, credits)
    assert len(text) <= DESCRIPTION_LIMIT
    assert text.endswith("Visuals: stock footage and photos from Pixabay.")
    assert "more, left out for length" in text and "x\n- and" in text   # cut between lines, not mid-line
    short = assemble_description(["Summary"], ["One source"], credits[:2])
    assert short.endswith(credits[1])   # a short list is credited in full


def test_repeated_still_keeps_one_zoom_instead_of_bouncing():
    from ytauto.stages.render import zoom_plan
    shots = [{"duration": 4.0, "still": "photo:a"}, {"duration": 4.0, "still": "photo:a"},
             {"duration": 2.0, "clip": {"path": "x"}}, {"duration": 3.0, "still": "photo:b"}]
    z = zoom_plan(shots)
    assert z[0][1] == z[1][0] and z[0][0] < z[0][1] < z[1][1]   # one continuous zoom-in across both shots
    assert 2 not in z and z[3][0] > z[3][1]                      # the next still zooms the other way


def test_label_art_draws_icon_and_highlight():
    from ytauto.schemas import LabelStyle
    from ytauto.stages.assets import ICON_FONT, default_style, label_image
    assert default_style("10 m ≈ 1 bar").highlight == "10"
    img = label_image(LabelStyle(label="Weak top-floor shower?", icon="no_such_icon", highlight="top-floor"), 1280, 720)
    assert img.mode == "RGBA" and img.size == (1280, 720)
    alpha = img.getchannel("A")
    assert alpha.getpixel((10, 10)) == 0 and alpha.getbbox()[1] > 720 // 2   # transparent, drawn in the lower part
    if ICON_FONT.exists():   # an unknown icon falls back to the default one rather than failing
        assert img.crop((95, 600, 160, 660)).getchannel("A").getextrema()[1] > 0


def test_kokoro_follows_line_pace_and_pauses(env, monkeypatch, tmp_path):
    import numpy as np
    from ytauto.schemas import ScriptLine
    from ytauto.stages import voice

    cfg, _, _ = env
    speeds = []

    class FakeKokoro:
        def create(self, text, voice, speed, lang):
            speeds.append(speed)
            return np.full(24000, 0.1, dtype=np.float32), 24000   # 1 s of "speech" per line

    monkeypatch.setattr(voice, "_kokoro_model", lambda: FakeKokoro())
    monkeypatch.setattr(voice, "ffmpeg", lambda *a, **k: None)
    lines = [ScriptLine(narration="It failed.", visual="v", on_screen_text="", pace="slow", pause_after=1.2),
             ScriptLine(narration="Then it worked.", visual="v", on_screen_text="", pace="fast", pause_after=0.2)]
    words = voice._kokoro(cfg, lines, tmp_path / "part.mp3")
    base = cfg.settings["voice"].get("kokoro_speed", 1.0)
    assert speeds == [base * 0.9, base * 1.07]
    assert words[2]["start"] == 2.2   # the second line starts after 1 s of speech and the 1.2 s pause


def test_cutout_photos_are_rejected():
    from PIL import Image, ImageDraw
    from ytauto.stages.assets import is_cutout
    scene = Image.radial_gradient("L").convert("RGB").resize((640, 360))
    on_white = Image.new("RGB", (640, 360), "white")
    ImageDraw.Draw(on_white).ellipse((200, 80, 440, 280), fill=(60, 70, 80))
    transparent = Image.new("RGBA", (640, 360), (0, 0, 0, 0))
    ImageDraw.Draw(transparent).rectangle((200, 80, 440, 280), fill=(90, 90, 90, 255))
    assert not is_cutout(scene) and is_cutout(on_white) and is_cutout(transparent)


def test_review_swaps_out_only_footage_a_shot_chose_itself():
    from ytauto.stages.review import rejections
    shots = [{"origin": "own", "source_key": "111"}, {"origin": "held", "source_key": "111"},
             {"origin": "own", "source_key": "https://pixabay.com/photos/x-9/"}, {"origin": "card", "source_key": ""}]
    issues = [{"shot": 1, "problem": "off_topic", "detail": ""},        # runs on shot 0's take: not that take's fault
              {"shot": 2, "problem": "cutout", "detail": ""},
              {"shot": 0, "problem": "label", "detail": ""},            # a label problem is not the footage's
              {"shot": 3, "problem": "off_topic", "detail": ""}]
    assert rejections(shots, issues) == ["https://pixabay.com/photos/x-9/"]
    borrowed = [{"origin": "section", "source_key": "222"}, {"origin": "broll", "source_key": "333"}]
    assert rejections(borrowed, [{"shot": 0, "problem": "off_topic", "detail": ""},     # fine for its own line
                                 {"shot": 1, "problem": "illustration", "detail": ""}]) == ["333"]


def test_label_text_never_draws_missing_glyph_boxes():
    from ytauto.stages.assets import LABEL_FONT, _label_font, _printable
    if not LABEL_FONT.exists():
        pytest.skip("label font not installed")
    f = _label_font(58)
    assert _printable("Sump → pump → tank", f) == "Sump › pump › tank"
    assert _printable("10 m ≈ 1 bar", f) == "10 m ≈ 1 bar"   # supported symbols stay


def test_visual_vetting_drops_rejected_candidates(env, tmp_path):
    from PIL import Image
    from ytauto.schemas import CandidateIssue, CandidateReview, StockSearch
    from ytauto.stages.assets import vet_candidates

    cfg, _, _ = env
    Image.new("RGB", (320, 180), "gray").save(tmp_path / "prev.jpg")
    items = [{"id": 1, "text": "water pump, pipe", "preview": "p1"}, {"id": 2, "text": "water pump, garden", "preview": "p2"}]

    class Source:
        name = "Fake"
        def _search(self, kind, query):
            return items if kind == "videos" else []
        def _download(self, url, name):
            return tmp_path / "prev.jpg"

    class StubLLM:
        def parse(self, prompt, images, **kw):
            assert "#0: pumps in plant room" in prompt and len(images) == 1
            return CandidateReview(rejects=[CandidateIssue(code="#0.1", problem="weak", detail="garden toy")])

    reviewed = {"pumps in plant room": {"1", "2"}}
    plan = {"pumps in plant room": StockSearch(visual="pumps in plant room", query="water pump", alt="pump", must="pump")}
    assert vet_candidates(cfg, StubLLM(), Source(), plan, reviewed, tmp_path / "work") == 1
    assert reviewed == {"pumps in plant room": {"1"}}


def test_clip_reuse_counts_appearances_not_shots():
    from ytauto.stages.review import clip_appearances
    shots = [{"source_key": "7", "clip": {}}, {"source_key": "7", "clip": {}},   # one take running on
             {"source_key": "8", "clip": {}}, {"source_key": "photo-1"},          # a photo is not a clip
             {"source_key": "7", "clip": {}}]
    assert clip_appearances(shots) == {"7": 2, "8": 1}


def test_uncovered_lines_get_new_visual_notes(env):
    from ytauto.schemas import Script, ScriptLine, ScriptSection, VisualFix, VisualFixes
    from ytauto.stages import script as script_stage
    from ytauto.stages.review import uncovered_lines

    shots = [{"line": 0, "origin": "own"}, {"line": 1, "origin": "section"}, {"line": 1, "origin": "held"},
             {"line": 2, "origin": "held"}, {"line": 2, "origin": "own"}]
    assert uncovered_lines(shots) == [1]

    cfg, _, _ = env
    s = Script(title="T", thumbnail_text="X", sources=[], sections=[ScriptSection(heading="The Spark", lines=[
        ScriptLine(narration="a", visual="v0", on_screen_text=""),
        ScriptLine(narration="Pressure drops at every valve.", visual="valve cutaway animation", on_screen_text="PRV")])])
    before = script_stage.voice_hash(s)

    class StubLLM:
        def parse(self, prompt, **kw):
            assert "Line 1" in prompt and "valve cutaway animation" in prompt
            return VisualFixes(fixes=[VisualFix(line=1, visual="brass pressure valve on pipe"), VisualFix(line=0, visual="x")])

    assert script_stage.revisualize(cfg, StubLLM(), s, [1]) == 1   # line 0 wasn't asked for
    assert s.lines()[1].visual == "brass pressure valve on pipe" and s.lines()[0].visual == "v0"
    assert script_stage.voice_hash(s) == before   # new visuals don't need a new voiceover


def test_thumbnail_text_fits_left_half_without_splitting_words():
    from ytauto.stages.metadata import _fit_thumb_text
    for text in ("A STACK OF BUILDINGS", "WATER CLIMBS IN RELAYS", "NO PIPE SEES 57 BAR"):
        wrapped, f = _fit_thumb_text(text)
        lines = wrapped.splitlines()
        assert " ".join(lines) == text and len(lines) <= 3          # whole words, nothing lost
        assert max(f.getlength(l) for l in lines) <= 600             # clear of the subject on the right
        assert all(len(l) > 2 for l in lines) and not any(l.split()[-1][0].isdigit() for l in lines[:-1])


def test_parallax_moves_near_things_more_than_far():
    import numpy as np
    from ytauto.stages import parallax
    pytest.importorskip("cv2")
    h, w = 90, 256
    rgb = np.repeat(np.repeat(np.arange(w, dtype=np.uint8)[None, :, None], h, 0), 3, 2)   # brightness = x position
    depth = np.zeros((h, w), np.float32)
    depth[:, w // 2:] = 1.0                                 # right half near, left half far
    first, last = list(parallax.frames(rgb, depth, 1.0, 1.08, 2, 1))
    assert np.array_equal(first, rgb)                       # zoom 1.0: the photo exactly as it is
    moved = np.abs(last.astype(int) - rgb.astype(int)).mean(axis=(0, 2))   # pixels each column shifted by
    assert moved[w // 2 + 10:w - 10].mean() > 1.5 * moved[10:w // 2 - 10].mean()   # the near half moves more


def test_extra_sources_keep_only_free_and_landscape_items(tmp_path, monkeypatch):
    from ytauto.stages import assets

    commons = {"query": {"pages": {
        "1": {"pageid": 1, "title": "File:Pump.jpg", "imageinfo": [{"url": "u1", "width": 1920, "height": 1080, "size": 10,
              "mime": "image/jpeg", "descriptionurl": "d1", "thumburl": "t1",
              "extmetadata": {"LicenseShortName": {"value": "Public domain"}, "Artist": {"value": "<a>Ann</a>"}}}]},
        "2": {"pageid": 2, "title": "File:Valve.jpg", "imageinfo": [{"url": "u2", "width": 1920, "height": 1080, "size": 10,
              "mime": "image/jpeg", "extmetadata": {"LicenseShortName": {"value": "CC BY-SA 4.0"}}}]},
        "3": {"pageid": 3, "title": "File:Tall.jpg", "imageinfo": [{"url": "u3", "width": 800, "height": 1200, "size": 10,
              "mime": "image/jpeg", "extmetadata": {"LicenseShortName": {"value": "CC0"}}}]}}}}
    src = assets.CommonsSource(tmp_path, 1080)
    monkeypatch.setattr(src, "_get", lambda url, params, headers=None: commons)
    photos = src._search("photos", "pump")
    assert [p["image"] for p in photos] == ["u1"] and photos[0]["user"] == "Ann" and photos[0]["src"] == "Wikimedia Commons"

    nasa = {"collection": {"items": [
        {"data": [{"nasa_id": "A 1", "title": "Water tank", "keywords": ["tank"], "description": "test stand"}],
         "links": [{"href": "https://x/A~thumb.jpg", "render": "image"}]},
        {"data": [{"nasa_id": "B", "title": "Poster", "description": "© Someone"}], "links": [{"href": "https://x/B~thumb.jpg", "render": "image"}]}]}}
    src = assets.NasaSource(tmp_path, 1080)
    monkeypatch.setattr(src, "_get", lambda url, params, headers=None: nasa)
    photos = src._search("photos", "water tank")
    assert [p["image"] for p in photos] == ["https://x/A~large.jpg"]   # copyrighted item skipped
    assert photos[0]["page"].endswith("A%201")


def test_performance_helpers_read_the_retention_curve():
    from ytauto.stages.analytics import _drops, _first_30s
    curve = [[0.0, 1.0], [0.05, 0.62], [0.1, 0.55], [0.5, 0.40], [1.0, 0.20]]
    assert round(_first_30s(curve, 600), 1) == 62.0                      # 0:30 of a 10-minute video is 5%
    timings = {"duration": 600, "lines": [{"index": 0, "start": 0}, {"index": 1, "start": 20}]}
    first = _drops(curve, timings, ["Hook line", "Second line"], n=1)[0]
    assert first.startswith("0:00") and "Hook line" in first and "-38.0" in first


def test_ai_clip_replaces_stock_for_its_line_and_holds_past_its_end(env, tmp_path):
    from ytauto.media_tools import duration, ffmpeg
    from ytauto.stages import assets, metadata, render, review
    cfg, _, _ = env
    d = tmp_path / "v"
    (d / "ai_clips").mkdir(parents=True)
    ffmpeg("-f", "lavfi", "-i", "testsrc=size=320x180:rate=24:duration=3", str(d / "ai_clips" / "line_007.mp4"))
    shots = [{"line": line, "section": 0, "visual": "x", "variant": 0, "label": "", "duration": 2.0} for line in (7, 7, 7, 8)]
    assets.make_shots(cfg, shots, d)
    # a 3 s clip on a 6 s line plays slowly across the whole line (at the 0.45 floor) instead of freezing at its end
    assert [s["clip"]["start"] for s in shots[:3]] == [0, 0.9, 1.8]
    assert all(abs(s["clip"]["rate"] - 0.45) < 1e-6 for s in shots[:3])
    assert shots[0]["origin"] == "ai_clip" and "clip" not in shots[3] and (d / "shot_003.jpg").exists()
    assert review.uncovered_lines(shots) == [8] and review.clip_appearances(shots)["ai:line_007.mp4"] == 1

    ffmpeg("-f", "lavfi", "-i", "sine=frequency=220:duration=8", str(d / "voice.mp3"))
    (d / "captions.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
    assert abs(duration(render.render(cfg, shots, d)) - 8) < 0.3

    many = [f"Video by Ann on Pixabay: https://pixabay.com/videos/clip-{i}" for i in range(300)]
    text = metadata.assemble_description(["Summary"], [], [*many, assets.AI_CREDIT])   # too many to list one by one
    assert "from Pixabay." in text and "AI-generated with Veo on Google Flow" in text


def test_video_only_never_uses_stock_photos_for_shots(env, tmp_path):
    from ytauto.stages import assets
    cfg, _, _ = env
    src = assets.PixabaySource.__new__(assets.PixabaySource)
    src.use_photos = False
    assert src.photo("anything", 0) is None
    assert cfg.settings["assets"]["prefer"] == "video_only" and cfg.settings["assets"]["extra_sources"] == []
    assert cfg.settings["render"]["parallax"] is False


def test_checks_before_the_render_leave_out_only_what_needs_the_file(env, tmp_path):
    from PIL import Image
    from ytauto.media_tools import ffmpeg
    from ytauto.schemas import Script, ScriptLine, ScriptSection
    from ytauto.stages import review, virality
    cfg, _, _ = env
    d = tmp_path / "v"
    d.mkdir()
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=220:duration=2", str(d / "voice.mp3"))
    line = ScriptLine(narration="Why?", visual="x", on_screen_text="")
    script = Script(title="t", thumbnail_text="t", sources=[], sections=[ScriptSection(heading="The Spark", lines=[line])])
    shots = [{"line": 0, "duration": 5.0, "label": "", "visual": "x"}, {"line": 0, "duration": 5.0, "label": "", "visual": "x"}]
    args = (cfg, script, 70, {"duration": 10}, shots, {}, {"passed": True, "checks": []}, [], [], d)
    before = {i["id"] for i in review.checklist(*args, rendered=False)["items"]}
    after = {i["id"] for i in review.checklist(*args)["items"]}
    assert after - before == review.AFTER_RENDER and len(after) == 24

    for n in range(2):
        Image.new("RGB", (64, 36), (n * 200, 0, 0)).save(d / f"shot_{n:03d}.jpg")
    from ytauto.stages import evidence
    ev = evidence.collect(cfg, d, script, {"lines": []}, shots, rendered=False)   # no final.mp4 needed
    assert ev["frames"] and ev["sheets"] and not ev["errors"] and not (d / "final.mp4").exists()
    assert any("after the render" in x for x in ev["not_measured"])


def test_lines_without_relevant_stock_go_to_flow():
    from ytauto.stages.review import lines_needing_clips
    shots = [{"line": 0, "origin": "own"}, {"line": 1, "origin": "section"}, {"line": 2, "origin": "own"},
             {"line": 3, "origin": "graphic"}, {"line": 4, "origin": "ai_clip"}, {"line": 5, "origin": "held"}]
    issues = [{"shot": 2, "problem": "off_topic"}, {"shot": 3, "problem": "off_topic"}, {"shot": 4, "problem": "off_topic"},
              {"shot": 0, "problem": "text"}]
    assert lines_needing_clips(shots, issues) == [1, 2, 5]   # a made clip or graphic is never sent back


def test_intro_shot_sits_after_the_spark_and_keeps_the_timeline(env):
    from ytauto.schemas import Script, ScriptLine, ScriptSection
    from ytauto.stages import render
    line = lambda t: ScriptLine(narration=t, visual=t, on_screen_text="")
    script = Script(title="t", thumbnail_text="t", sources=[], sections=[
        ScriptSection(heading="The Spark", lines=[line("a")]), ScriptSection(heading="Next", lines=[line("b")])])
    timings = {"duration": 20.0, "intro": {"start": 5.0, "seconds": 4.0},
               "lines": [{"start": 0.0, "end": 4.5}, {"start": 9.3, "end": 19.0}]}
    shots = render.storyboard(script, timings)
    at = next(i for i, s in enumerate(shots) if s.get("intro"))
    assert shots[at + 1]["line"] == 1 and shots[at - 1]["line"] == 0
    assert abs(sum(s["duration"] for s in shots[:at]) - 5.0) < 0.01 and abs(shots[at]["duration"] - 4.3) < 0.01
    assert abs(sum(s["duration"] for s in shots) - 20.0) < 0.02   # picture and voice stay in sync


def test_intro_builds_with_audible_sound(env, tmp_path, monkeypatch):
    from ytauto.media_tools import duration, ffmpeg, probe
    from ytauto.stages import intro
    cfg, _, _ = env
    monkeypatch.setattr(intro, "ROOT", tmp_path)
    (tmp_path / "assets").mkdir()
    out = intro.ensure(cfg)
    assert abs(duration(out) - intro.SECONDS) < 0.2
    assert {s["codec_type"] for s in probe(out)["streams"]} == {"video", "audio"}
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=220:duration=1", str(tmp_path / "like.mp3"))
    intro.audio(cfg, tmp_path / "like.mp3", tmp_path / "sting.mp3")
    assert (tmp_path / "sting.mp3").exists()


def test_short_is_vertical_and_cut_to_whole_lines_under_a_minute(env, tmp_path):
    from ytauto.media_tools import duration, ffmpeg, probe
    from ytauto.schemas import Script, ScriptLine, ScriptSection, ShortPlan
    from ytauto.stages import shorts
    cfg, _, llm = env
    timings = {"duration": 100.0, "lines": [{"start": s, "end": s + 19} for s in range(0, 100, 20)]}
    assert shorts.span(ShortPlan(start_line=1, end_line=4, title="t"), timings)[1:] == (40.0, 2)
    d = tmp_path / "v"
    d.mkdir()
    ffmpeg("-f", "lavfi", "-i", "testsrc=size=320x180:rate=24:duration=100", "-f", "lavfi", "-i", "sine=duration=100",
           "-shortest", str(d / "final.mp4"))
    line = ScriptLine(narration="n", visual="v", on_screen_text="")
    script = Script(title="A title", thumbnail_text="t", sources=[], sections=[
        ScriptSection(heading="The Spark", lines=[line]), ScriptSection(heading="B", lines=[line, line, line, line])])
    short = shorts.make(cfg, llm, script, timings, d, ["Shorts", "science"])
    v = next(s for s in probe(d / "short.mp4")["streams"] if s["codec_type"] == "video")
    assert (v["width"], v["height"]) == (1080, 1920) and duration(d / "short.mp4") <= 60
    assert short["hashtags"] == ["Shorts", "science"]


def test_hashtags_only_keep_measured_tags_and_sets_differ(env, tmp_path, monkeypatch):
    from ytauto.schemas import HashtagPlan, Script, ScriptLine, ScriptSection, SearchPhrases
    from ytauto.stages import shorts
    cfg, _, _ = env
    monkeypatch.setattr(shorts, "_measured", lambda q, d: [{"tag": "maths" if d == "long" else "mathshorts", "videos": 3}])
    monkeypatch.setattr(shorts, "env", lambda *a, **k: "key")

    class Fake:
        def parse(self, *, schema, **k):
            return SearchPhrases(queries=["maths"]) if schema is SearchPhrases else \
                HashtagPlan(long=["#Maths", "invented"], short=["mathshorts"])

    class Live:
        dry_run, settings = False, cfg.settings

    line = ScriptLine(narration="n", visual="v", on_screen_text="")
    script = Script(title="t", thumbnail_text="t", sources=[], sections=[ScriptSection(heading="The Spark", lines=[line])])
    tags = shorts.hashtags(Live, Fake(), script, tmp_path)
    assert tags["long"] == ["maths"] and tags["short"] == ["Shorts", "mathshorts"]


@pytest.mark.parametrize("passes_after, status", [(1, Status.SCRIPT_READY), (99, Status.SCRIPT_NEEDS_REVIEW)])
def test_curiosity_audit_gates_the_script(env, monkeypatch, passes_after, status):
    from ytauto.schemas import CuriosityCheck, CuriosityReview
    cfg, db, llm = env
    calls = []

    def audit(*a):
        calls.append(1)
        bad = len(calls) <= passes_after
        return CuriosityReview(checks=[CuriosityCheck(question=q, ok=True, fix="") for q in scorer.CURIOSITY_QUESTIONS],
                               unpaid_loops=["who found it?"] * (100 - len(calls)) if bad else [], flat_stretches=[])

    monkeypatch.setattr(scorer, "curiosity_audit", audit)
    vid = db.create_video(Status.IDEA_APPROVED, pillar="how_it_works", title="t", premise="p", idea={}, outlier_ratio=5)
    _save_brief(cfg, vid)
    scorer.write_and_improve(cfg, db, llm, db.get(vid))
    assert db.get(vid)["status"] == status, db.get(vid)["score_card"]["approval"]
    assert "curiosity" in db.get(vid)["score_card"]



def _script(lines_by_section, sources=3):
    from ytauto.schemas import Script, ScriptLine, ScriptSection
    import itertools
    n = itertools.count()   # each line its own visual note, as in a real script (the same note everywhere is flagged)
    return Script(title="A title", thumbnail_text="Three short words", sources=[f"Test Journal, \"Study {i}\", https://doi.org/10.5555/test.{i}" for i in range(sources)],
                  sections=[ScriptSection(heading=h, lines=[ScriptLine(narration=t, visual=f"a clear visual note {next(n)}", on_screen_text=lab)
                                                            for t, lab in rows]) for h, rows in lines_by_section])


def test_validate_names_each_broken_rule_and_line(env):
    cfg, _, _ = env
    outro = cfg.niche["signature_outro"]
    good = _script([("The Spark", [("Why does it vanish?", "")]), ("A", [("x " * 30, "")]), ("B", [("y " * 30, "")]),
                    ("The Proof", [("z " * 30, ""), (outro, "")])])
    issues = [i for i in scorer.validate(cfg, good) if not i.startswith("Length")]
    assert issues == []
    bad = _script([("The Spark", [("One two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
                                   "sixteen seventeen eighteen nineteen twenty twentyone", "")]),
                   ("A", [("The tower was built in the year nineteen ninety in the desert", "a label that is far too long here"),
                          ("The tower was built in the year nineteen ninety in the desert!", "")]),
                   ("The Proof", [(outro, ""), ("after the outro", "")])], sources=1)
    text = " ".join(scorer.validate(cfg, bad))
    for expected in ("Line 0 runs past", "at least 4 sections", "Lines 2: repeating", "Lines 1: on-screen text",
                     "outro must be the last line", "Only 1 sources"):
        assert expected in text, expected


def test_retention_segments_are_semantic_estimates_and_a_weak_opening_blocks(env):
    cfg, _, _ = env
    s = _script([("The Spark", [("plain words " * 20, "")]), ("A", [("more plain words " * 60, "")]),
                 ("B", [("Was it real?", "")]), ("The Proof", [(cfg.niche["signature_outro"], "")])])
    segs = scorer.segments(cfg, s)
    assert [(a, b) for a, b, _, _ in segs][0][0] == 0 and segs[-1][1] == len(s.lines()) - 1
    audit = scorer._fake_audit(segs)
    audit.segments[0].risk, audit.segments[0].curiosity = "high", 2
    r = scorer.retention_report(cfg, s, audit)
    assert r["estimated"] and not r["opening_ok"] and r["segments"][0]["risk"] == "high"
    slow = s.model_copy(deep=True)
    for l in slow.lines():
        l.pace = "slow"
    assert scorer.duration(cfg, slow) > scorer.duration(cfg, s)          # pace marks change the estimate
    assert scorer.timeline(cfg, s, [0, 1, 2, 3]) == [0, 1, 2, 3]          # measured timings win when given


def test_revise_sections_changes_only_the_sections_named(env, monkeypatch):
    from ytauto.schemas import ScriptLine, ScriptSection, SectionRewrites
    from ytauto.stages import script as st
    cfg, _, _ = env
    s = _script([("The Spark", [("a?", "")]), ("A", [("b", "")]), ("B", [("c", "")]), ("The Proof", [(cfg.niche["signature_outro"], "")])])

    class Stub:
        def parse(self, *, schema, **k):
            assert schema is SectionRewrites
            return SectionRewrites(sections=[ScriptSection(heading="B", lines=[ScriptLine(narration="new c", visual="v v", on_screen_text="")])])

    out = st.revise_sections(cfg, Stub(), s, ["Line 2 is unsupported: c Fix: say it plainly"])
    assert [l.narration for l in out.lines()] == ["a?", "b", "new c", cfg.niche["signature_outro"]]


def test_brief_problems_are_caught_in_code(env):
    from ytauto.stages import brief
    cfg, _, llm = env
    b = brief.make(cfg, llm, {"pillar": "how_it_works", "title": "t", "premise": "p", "idea": {}})
    assert brief.problems(b) == []
    b.outline[0].claim_ids = [99]
    b.hooks = b.hooks[:2]
    assert len(brief.problems(b)) == 2


def test_llm_retries_one_malformed_answer(env, monkeypatch):
    from ytauto import llm as llm_mod
    from ytauto.schemas import SearchPhrases
    cfg, _, _ = env
    client = llm_mod.LLM.__new__(llm_mod.LLM)
    client.cfg, client.cli = type("C", (), {"dry_run": False})(), "claude"
    calls = []

    def fake(*a):
        calls.append(1)
        if len(calls) == 1:
            raise llm_mod.LLMError("Claude Code answer was not valid JSON: {")
        return SearchPhrases(queries=["ok"])

    client._parse_cli = fake
    assert client.parse(system="s", prompt="p", schema=SearchPhrases, effort="low", fake=None).queries == ["ok"]
    assert len(calls) == 2


def test_writer_lessons_are_labelled_as_measured(env):
    from ytauto.stages import analytics
    cfg, db, _ = env
    assert analytics.lessons_for_writer(cfg, db) in ("", ) or "MEASURED" in analytics.lessons_for_writer(cfg, db)



# ---------------------------------------------------------------- scorer: failures never pass

def _save_brief(cfg, vid):
    from ytauto.stages import brief
    brief.save(cfg.video_dir(vid), brief._fake({}))


class StubLLM:
    """Answers each schema with the scorer's own dry-run fake unless told otherwise; `fail` raises LLMError."""

    def __init__(self, answers=None, fail=()):
        self.answers, self.fail, self.calls = answers or {}, set(fail), []

    def parse(self, *, schema, fake, **k):
        from ytauto.llm import LLMError
        self.calls.append(schema.__name__)
        if schema.__name__ in self.fail:
            raise LLMError("Claude Code error: connection error")
        answer = self.answers.get(schema.__name__)
        if answer is None:
            return fake()
        return answer() if callable(answer) else answer


def _card(cfg, score=8, **override):
    return ScoreCard(summary="ok", scores=[CriterionScore(criterion=c, score=override.get(c, score), weakest_line="b",
                                                          fix="do x", reason="r") for c in scorer.llm_criteria(cfg)])


def _good(cfg):
    return _script([("The Spark", [("Why does it vanish?", "")]), ("A", [("b " * 10, "")]), ("B", [("c " * 10, "")]),
                    ("The Proof", [("d " * 10, ""), (cfg.niche["signature_outro"], "")])])


EVIDENCE = "[1] (supported) A fact. | source: https://example.org/a"


def _assess(cfg, llm, script=None, video=None, evidence=EVIDENCE):
    cfg.settings["scoring"]["blocking_rules"] = []   # test scripts are short; length is tested on its own
    return scorer.assess(cfg, llm, script or _good(cfg), video or {"idea": {}}, evidence)


def test_empty_scripts_and_sections_give_errors_not_exceptions(env):
    from ytauto.schemas import Script, ScriptLine, ScriptSection
    cfg, _, _ = env
    empty = Script(title="", thumbnail_text="", sections=[], sources=[])
    text = " ".join(scorer.validate(cfg, empty))
    assert "no sections" in text and "Only 0 sources" in text and "no title" in text
    hollow = Script(title="t", thumbnail_text="x", sources=["a", "b", "c"],
                    sections=[ScriptSection(heading="The Spark", lines=[]), ScriptSection(heading="The Proof", lines=[])])
    assert any("have no lines" in m for m in scorer.validate(cfg, hollow))
    assert scorer.segments(cfg, hollow) == [] and scorer.duration(cfg, hollow) == 0
    mute = _good(cfg)
    mute.sections[1].lines[0].narration = "  "
    assert any("have no narration" in m for m in scorer.blocking_structure(cfg, mute))
    state = _assess(cfg, StubLLM(), empty)
    assert state["failures"] and scorer.approval(cfg, state)


def test_missing_sources_and_structure_always_block(env):
    cfg, _, _ = env
    s = _good(cfg)
    s.sources = ["only one"]
    state = _assess(cfg, StubLLM({"ScoreCard": _card(cfg, 10)}), s)
    assert state["score"] == 100 and any("sources" in r for r in scorer.approval(cfg, state))


def test_editorial_rules_block_only_when_configured(env):
    cfg, _, _ = env
    long_label = _good(cfg)
    long_label.sections[1].lines[0].on_screen_text = "one two three four five six seven"
    cfg.settings["scoring"]["blocking_rules"] = []
    assert scorer.validate(cfg, long_label) and not scorer.blocking_structure(cfg, long_label)
    cfg.settings["scoring"]["blocking_rules"] = ["label_length"]
    assert scorer.blocking_structure(cfg, long_label)


def test_llm_failures_are_retried_then_need_a_human(env):
    cfg, db, _ = env
    llm = StubLLM(fail={"ScoreCard"})
    j = scorer.judge(cfg, llm, _good(cfg))
    runs, retries = cfg.settings["scoring"]["judge_runs"], cfg.settings["scoring"]["judge_retries"]
    assert j.failure and llm.calls.count("ScoreCard") == runs * (1 + retries)
    vid = db.create_video(Status.BRIEF_APPROVED, pillar="how_it_works", title="t", premise="p", idea={}, outlier_ratio=5)
    _save_brief(cfg, vid)
    scorer.write_and_improve(cfg, db, llm, db.get(vid))
    v = db.get(vid)
    assert v["status"] == Status.EVALUATION_FAILED and v["score_card"]["failures"]
    assert "SectionRewrites" not in llm.calls and "Script" in llm.calls        # written, judged, no blind rewrites
    assert "Evaluation failed" in (cfg.video_dir(vid) / "script_review.md").read_text(encoding="utf-8")


def test_invalid_or_incomplete_judge_answers_are_failures(env):
    cfg, _, _ = env
    missing = ScoreCard(summary="", scores=_card(cfg).scores[:-1])
    j = scorer.judge(cfg, StubLLM({"ScoreCard": missing}), _good(cfg))
    assert j.failure and "not scored" in j.failure
    wild = _card(cfg, 8, hook=42)
    assert "outside 0-10" in scorer.judge(cfg, StubLLM({"ScoreCard": wild}), _good(cfg)).failure
    cfg.settings["scoring"]["judge_runs"] = 0
    assert scorer.judge(cfg, StubLLM(), _good(cfg)).failure      # zero runs: a failure, not a crash or a pass


def test_a_failed_check_never_counts_as_a_pass(env):
    cfg, _, _ = env
    for schema in ("ClaimVerification", "RetentionAudit", "PackagingReview"):
        state = _assess(cfg, StubLLM({"ScoreCard": _card(cfg, 10)}, fail={schema}))
        assert state["failures"] and scorer.approval(cfg, state), schema
    no_evidence = _assess(cfg, StubLLM({"ScoreCard": _card(cfg, 10)}), evidence="")
    assert any("evidence" in f for f in no_evidence["failures"])


def test_judge_disagreement_is_flagged_with_a_tiebreak_and_median_fix(env):
    cfg, _, _ = env
    harsh = _card(cfg, 8, hook=2)
    harsh.scores[0].fix = "harsh fix"
    answers = iter([_card(cfg, 8), harsh, _card(cfg, 8)])
    llm = StubLLM({"ScoreCard": lambda: next(answers)})
    j = scorer.judge(cfg, llm, _good(cfg))
    hook = next(c for c in j.scores if c.criterion == "hook")
    assert llm.calls.count("ScoreCard") == 3                  # two runs plus one tie-break
    assert hook.runs == [8, 2, 8] and hook.disputed and hook.fix == "do x"   # not the lone harsh run's fix
    assert "hook" in j.disputed and "Disputed" in j.summary and hook.common_weakness


def test_rubric_weights_are_validated():
    from ytauto.config import rubric_problems
    assert rubric_problems({"criteria": {"a": {"weight": 60, "guide": "g"}, "b": {"weight": 40, "guide": "g"}}}) == []
    assert rubric_problems({"criteria": {"a": {"weight": 60, "guide": "g"}, "b": {"weight": 30, "guide": "g"}}})
    assert rubric_problems({"criteria": {"a": {"weight": -5, "guide": "g"}, "b": {"weight": 105, "guide": "g"}}})
    assert rubric_problems({"criteria": {"a": {"weight": "x", "guide": ""}}})
    assert rubric_problems({}) == ["no criteria defined"]


def test_topic_potential_is_separate_from_script_quality(env):
    from datetime import date
    cfg, _, _ = env
    assert scorer.topic_potential(cfg, {"outlier_ratio": -4, "idea": {}})["parts"]["competitor_performance"] == 0
    unknown = scorer.topic_potential(cfg, {"outlier_ratio": None, "idea": {}})
    assert unknown["score"] is None and unknown["known"].startswith("0 ")
    hot_idea = {"signals": [{"views": 5_000_000, "channel": c, "published": "2026-11-01"} for c in "abcde"]}
    hot = scorer.topic_potential(cfg, {"outlier_ratio": 20, "idea": hot_idea}, today=date(2026, 11, 8))
    assert hot["score"] > 80
    weak_script = _card(cfg, 3)
    llm = StubLLM({"ScoreCard": weak_script})
    popular = _assess(cfg, llm, video={"outlier_ratio": 20, "idea": hot_idea})
    obscure = _assess(cfg, StubLLM({"ScoreCard": _card(cfg, 9)}), video={"outlier_ratio": None, "idea": {}})
    assert popular["score"] == 30 and scorer.approval(cfg, popular)        # demand can't rescue a weak script
    assert obscure["score"] == 90 and not scorer.approval(cfg, obscure)    # no demand data doesn't sink a good one


def test_claims_without_evidence_never_pass(env):
    from ytauto.schemas import ClaimVerification, VerifiedClaim
    cfg, _, _ = env

    def claim(status, critical=True, excerpt="the source says so", url="https://x.org"):
        return VerifiedClaim(id=1, where="line 1", line=1, claim="c", source_url=url, source_date="unknown", excerpt=excerpt,
                             status=status, confidence="high", critical=critical, problem="", fix="say less")
    assert scorer.tidy_claims([claim("VERIFIED", excerpt="")])[0].status == "UNSUPPORTED"
    assert scorer.tidy_claims([claim("probably fine")])[0].status == "NEEDS_HUMAN_REVIEW"
    assert scorer.fact_blocks([claim("CONTRADICTED", critical=False)])
    assert scorer.fact_blocks([claim("UNSUPPORTED")]) and not scorer.fact_blocks([claim("UNSUPPORTED", critical=False)])
    assert scorer.fact_fixes([claim("UNSUPPORTED", critical=False)])
    for status in ("UNSUPPORTED", "CONTRADICTED"):
        state = _assess(cfg, StubLLM({"ScoreCard": _card(cfg, 10), "ClaimVerification": ClaimVerification(claims=[claim(status)])}))
        assert any(status in r for r in scorer.approval(cfg, state))


def test_unpaid_loops_and_failed_questions_block(env):
    from ytauto.schemas import CuriosityCheck
    cfg, _, _ = env
    segs = scorer.segments(cfg, _good(cfg))
    audit = scorer._fake_audit(segs)
    audit.unpaid_loops = ["who found it?"]
    state = _assess(cfg, StubLLM({"ScoreCard": _card(cfg, 10), "RetentionAudit": audit}))
    assert any("who found it" in r for r in scorer.approval(cfg, state))
    audit2 = scorer._fake_audit(segs)
    audit2.checks[0] = CuriosityCheck(question=audit2.checks[0].question, ok=False, fix="open on the twist")
    assert scorer.approval(cfg, _assess(cfg, StubLLM({"ScoreCard": _card(cfg, 10), "RetentionAudit": audit2})))
    short = scorer._fake_audit(segs)
    short.segments = short.segments[1:]                    # segments that don't match the ones asked: incomplete
    assert _assess(cfg, StubLLM({"ScoreCard": _card(cfg, 10), "RetentionAudit": short}))["failures"]


def test_misleading_packaging_blocks(env):
    cfg, _, _ = env
    p = scorer._fake_packaging()
    p.misleading, p.misleading_note = True, "promises a cure"
    state = _assess(cfg, StubLLM({"ScoreCard": _card(cfg, 10), "PackagingReview": p}))
    assert any("misleading" in r for r in scorer.approval(cfg, state))


def test_score_boundary_and_the_single_approval_rule(env):
    cfg, _, _ = env
    cfg.settings["scoring"]["script_threshold"] = 70
    at = _assess(cfg, StubLLM({"ScoreCard": _card(cfg, 7)}))
    assert at["score"] == 70 and scorer.approval(cfg, at) == []
    under = _assess(cfg, StubLLM({"ScoreCard": _card(cfg, 7, hook=6)}))
    assert under["score"] == 68.5 and scorer.approval(cfg, under)


def test_fixes_follow_priority_and_leave_publishable_criteria_alone(env):
    cfg, _, _ = env
    s = _good(cfg)
    s.sources = ["x"]
    state = _assess(cfg, StubLLM({"ScoreCard": _card(cfg, 8, hook=5, storytelling=6, payoff_ending=6)}), s)
    fixes = state["fixes"]
    assert "sources" in fixes[0]                                     # structure first
    order = [next(i for i, f in enumerate(fixes) if f.startswith(c)) for c in ("hook", "storytelling", "payoff_ending")]
    assert order == sorted(order)                                    # then the creative criteria in priority order
    assert "Line 1" in next(f for f in fixes if f.startswith("hook"))   # quoted line located for a section rewrite
    assert not any(f.startswith(("originality", "information_value", "emotional_engagement")) for f in fixes)   # an 8 is accepted


def test_rewrites_that_regress_are_rejected(env):
    cfg, _, _ = env
    old = _assess(cfg, StubLLM({"ScoreCard": _card(cfg, 7)}))
    broken = _good(cfg)
    broken.sections[-1].lines = broken.sections[-1].lines[:-1]      # the outro is gone
    keep, why = scorer.compare(cfg, _assess(cfg, StubLLM({"ScoreCard": _card(cfg, 10)}), broken), old)
    assert not keep and "mandatory" in why
    from ytauto.schemas import ClaimVerification, VerifiedClaim
    bad_fact = ClaimVerification(claims=[VerifiedClaim(id=1, where="line 1", line=1, claim="c", source_url="", source_date="",
                                                       excerpt="", status="CONTRADICTED", confidence="high", critical=True,
                                                       problem="contradicted", fix="")])
    keep, why = scorer.compare(cfg, _assess(cfg, StubLLM({"ScoreCard": _card(cfg, 10), "ClaimVerification": bad_fact})), old)
    assert not keep and "factual" in why
    keep, why = scorer.compare(cfg, _assess(cfg, StubLLM({"ScoreCard": _card(cfg, 7, hook=8)})), old)
    assert not keep and "minimum gain" in why
    keep, why = scorer.compare(cfg, _assess(cfg, StubLLM({"ScoreCard": _card(cfg, 9, hook=4)})), old)
    assert not keep and "critical criterion under its minimum: hook 7->4" in why   # a higher total can't buy a broken hook
    keep, why = scorer.compare(cfg, _assess(cfg, StubLLM({"ScoreCard": _card(cfg, 9, originality=5)})), old)
    assert keep and "regressions: originality 7->5" in why                         # a non-critical drop is reported, not fatal
    keep, why = scorer.compare(cfg, _assess(cfg, StubLLM({"ScoreCard": _card(cfg, 10)}, fail={"ScoreCard"})), old)
    assert not keep and "evaluation failed" in why


def test_loop_keeps_the_best_version_and_logs_why(env, monkeypatch):
    from ytauto.stages import script as st
    cfg, db, _ = env
    cfg.settings["scoring"].update(script_threshold=95, max_attempts=3, patience=1)
    vid = db.create_video(Status.BRIEF_APPROVED, pillar="how_it_works", title="t", premise="p", idea={}, outlier_ratio=5)
    _save_brief(cfg, vid)
    llm = StubLLM({"ScoreCard": lambda: _card(cfg, current[0])})
    current = [7]

    def revise(cfg, llm, script, fixes):
        current[0] = next(scores_after)
        new = script.model_copy(deep=True)
        new.sections[1].lines[0].narration += " (revised)"
        return new
    scores_after = iter([9, 6])   # a better rewrite, then a worse one
    monkeypatch.setattr(st, "revise_sections", revise)
    scorer.write_and_improve(cfg, db, llm, db.get(vid))
    v = db.get(vid)
    assert v["script_score"] == 90 and v["status"] == Status.SCRIPT_NEEDS_REVIEW      # best kept; 90 < 95
    review = (cfg.video_dir(vid) / "script_review.md").read_text(encoding="utf-8")
    assert "| rewrite 1 | yes |" in review and "| rewrite 2 | no |" in review and "Topic potential" in review
    assert "not YouTube audience retention" in review


def test_default_config_blocks_on_length_and_judges_twice():
    from ytauto.config import _load_yaml
    s = _load_yaml("settings.yaml")["scoring"]
    assert "length" in s["blocking_rules"] and s["judge_runs"] >= 2 and s["script_threshold"] == 70



# ---------------------------------------------------------------- Stage 5c: checklist, score, gates, approval, upload

import dataclasses

from ytauto import publishing
from ytauto.stages import evidence, licensing, virality

ALL_GATES_PASS = [{"id": g, "status": "PASS", "ok": True, "evidence": "ok"} for g in virality.GATES]


def _doc():
    return virality.DOC.read_text(encoding="utf-8")


def _problems(text):
    return virality.parse_checklist(text)[1]


def test_checklist_has_stable_ids_tags_and_a_check_per_gate():
    c = virality.load_checklist()
    assert [x["cat"] for x in c["categories"]] == list("ABCDEFG") and sum(x["max"] for x in c["categories"]) == 100
    assert sum(len(x["items"]) for x in c["categories"]) == 57 and [g["id"] for g in c["gates"]] == list(virality.GATES)
    item = {i["id"]: i for x in c["categories"] for i in x["items"]}
    assert item["F3"]["na"] == "no music" and item["F6"]["after_render"] and item["B7"]["critical"]
    assert not item["C1"]["na"] and "_(" not in item["F5"]["text"]
    assert {x["cat"]: x["fixed_by"] for x in c["categories"]}["B"] == "packaging"
    assert virality.band(85) == "Strong: minor improvements" and virality.band(42).startswith("Reject")


@pytest.mark.parametrize("edit, expected", [
    (lambda t: t.replace("### B. Title", "### A. Title"), "duplicate category ID A"),
    (lambda t: t.replace("**C2**", "**C1**"), "duplicate item ID C1"),
    (lambda t: t.replace("**gate:facts**", "**gate:vibes**"), "gate vibes has no check in code"),
    (lambda t: t.replace("**gate:facts**", "**gate:vibes**"), "gate facts is checked in code but missing"),
    (lambda t: t.replace("Opening hook — 15 points", "Opening hook — 25 points"), "sum to 110"),
    (lambda t: re.sub(r"(### G\. .*?\n\n\*Fixed by: script\*\n\n)(- \[ \] .*\n)+", r"\1", t), "category G has no items"),
    (lambda t: t.replace("- [ ] **D3** ", "- [ ] "), "item without a **ID**"),
    (lambda t: t.replace("properly licensed. _(N/A: no music)_", "properly licensed. _(N/A: boring)_"), "unknown N/A condition"),
    (lambda t: t.replace("*Fixed by: production*", ""), "category F: '*Fixed by"),
    (lambda t: t.replace("## 3. Mandatory publishing gates", "## 3. Gates"), "no \"## 3. Mandatory publishing gates\""),
    (lambda t: t.replace("**B7**", "**B9**"), "depends on item B7"),
])
def test_checklist_validation_catches_every_structural_problem(edit, expected):
    assert any(expected in p for p in _problems(edit(_doc()))), _problems(edit(_doc()))


def test_reordering_and_rewording_items_keeps_ids_and_gates(tmp_path, monkeypatch):
    text = _doc()
    a = re.search(r"^- \[ \] \*\*C1\*\* .*$", text, re.M).group(0)
    b = re.search(r"^- \[ \] \*\*C2\*\* .*$", text, re.M).group(0)
    swapped = text.replace(a, "@@").replace(b, a).replace("@@", b.replace("curiosity gap", "real curiosity gap"))
    parsed, problems = virality.parse_checklist(swapped)
    assert not problems
    assert [i["id"] for i in parsed["categories"][2]["items"]][:2] == ["C2", "C1"]
    bad = tmp_path / "bad.md"
    bad.write_text(text.replace("**C2**", "**C1**"), encoding="utf-8")
    with pytest.raises(virality.ChecklistError):
        virality.load_checklist(bad)
    monkeypatch.setattr(virality, "DOC", bad)
    vir = virality.score(get_config(), None, None, {}, [], {}, {}, {}, tmp_path, rendered=True, ev={})
    assert vir["status"] == "EVALUATION_ERROR" and vir["items"] == []


class VirLLM:
    """Answers the virality judge with `runs` (one ViralityReview per call, cycling), facts with `claims`."""

    def __init__(self, runs=None, claims=None, fail=()):
        self.runs, self.claims, self.fail, self.calls = runs or [], claims, set(fail), []

    def parse(self, *, schema, fake, **k):
        from ytauto.llm import LLMError
        self.calls.append(schema.__name__)
        if schema.__name__ in self.fail:
            raise LLMError("Claude Code error: connection error")
        if schema.__name__ == "ViralityReview" and self.runs:
            r = self.runs[(self.calls.count("ViralityReview") - 1) % len(self.runs)]
            return r() if callable(r) else r
        if schema.__name__ == "ClaimVerification" and self.claims is not None:
            return self.claims
        return fake()


def _items(rendered=True):
    c = virality.load_checklist()
    return [i for x in c["categories"] for i in x["items"] if not (i["na"] == "no music") and (rendered or not i["after_render"])]


def _review(verdict="pass", **override):
    from ytauto.schemas import ItemVerdict, ViralityReview
    return ViralityReview(summary="ok", items=[ItemVerdict(id=i["id"], verdict=override.get(i["id"], verdict), reason="r", fix="f")
                                               for i in _items()])


def _ev(d, rendered=True):
    d.mkdir(parents=True, exist_ok=True)
    return {"dir": str(d), "rendered": rendered, "errors": [], "not_measured": [], "frames": [{"t": 0.5, "why": "opening", "path": ""}],
            "sheets": [], "audio": None, "picture": None, "speech": None, "captions": None}


def _score(cfg, tmp_path, llm, rendered=True):
    from ytauto.schemas import Script, ScriptLine, ScriptSection
    script = Script(title="T", thumbnail_text="X", sources=["s"], sections=[ScriptSection(heading="The Spark", lines=[
        ScriptLine(narration="Why?", visual="v", on_screen_text="")])])
    return virality.score(cfg, llm, script, {"id": 1}, [], {"titles": ["T"], "thumbnails": []}, {"checks": []}, {"items": []},
                          tmp_path, rendered, ev=_ev(tmp_path / "ev", rendered))


def test_score_all_pass_all_fail_and_mixed(env, tmp_path):
    cfg, _, _ = env
    best = _score(cfg, tmp_path, VirLLM([_review("pass")]))
    assert best["score"] == 100 and best["status"] == "SCORED" and not best["errors"]
    assert {i["id"]: i["status"] for i in best["items"]}["F3"] == "NA"          # no music: decided in code
    assert len(best["items"]) == 57                                           # every item is reported
    assert _score(cfg, tmp_path, VirLLM([_review("fail")]))["score"] == 0
    mixed = _score(cfg, tmp_path, VirLLM([_review("pass", C1="fail")]))
    c = next(x for x in mixed["categories"] if x["cat"] == "C")
    assert c["points"] == round(15 * 7 / 8, 1) and c["failed"] == 1 and mixed["score"] == round(100 - 15 / 8, 1)   # C has 8 items
    assert sum(x["points"] for x in mixed["categories"]) == pytest.approx(mixed["score"], abs=0.05)
    assert virality.revision_fixes(mixed)[0].startswith(next(i["text"] for i in _items() if i["id"] == "C1"))
    assert virality.packaging_fixes(_score(cfg, tmp_path, VirLLM([_review("pass", B1="fail")])))


@pytest.mark.parametrize("broken", ["missing", "invalid", "duplicate", "unknown"])
def test_invalid_judge_answers_never_make_a_normal_score(env, tmp_path, broken):
    from ytauto.schemas import ItemVerdict
    cfg, _, _ = env
    r = _review("pass")
    if broken == "missing":
        r.items = r.items[1:]
    elif broken == "invalid":
        r.items[0].verdict = "maybe"
    elif broken == "duplicate":
        r.items.append(r.items[0])
    else:
        r.items.append(ItemVerdict(id="Z9", verdict="pass", reason="", fix=""))
    llm = VirLLM([r])
    vir = _score(cfg, tmp_path, llm)
    assert vir["status"] == "EVALUATION_ERROR" and vir["runs"] == 0
    assert all(i["status"] in ("NOT_SCORED", "NA") for i in vir["items"])    # nothing became a pass
    assert llm.calls.count("ViralityReview") == cfg.settings["virality"]["judge_runs"] * (1 + cfg.settings["virality"]["judge_retries"])
    assert publishing.decide(virality.to_json(vir, ALL_GATES_PASS), ALL_GATES_PASS)["status"] == "EVALUATION_ERROR"


def test_zero_runs_and_a_failed_run_are_errors_not_scores(env, tmp_path):
    cfg, _, _ = env
    cfg.settings["virality"]["judge_runs"] = 0
    assert _score(cfg, tmp_path, VirLLM([_review()]))["status"] == "EVALUATION_ERROR"
    cfg.settings["virality"]["judge_runs"] = 2
    answers = iter([_review(), None, None])

    def flaky():
        r = next(answers)
        if r is None:
            from ytauto.llm import LLMError
            raise LLMError("Claude Code error: timeout")
        return r
    vir = _score(cfg, tmp_path, VirLLM([flaky]))
    assert vir["runs"] == 1 and vir["status"] == "EVALUATION_ERROR" and any("failed after" in e for e in vir["errors"])


def test_judges_disagreeing_is_explicit_and_critical_items_need_you(env, tmp_path):
    cfg, _, _ = env
    cfg.settings["virality"]["judge_runs"] = 2      # two runs: a 1-1 split is a tie
    vir = _score(cfg, tmp_path, VirLLM([_review("pass"), _review("pass", C1="fail", B7="fail")]))
    c1 = next(i for i in vir["items"] if i["id"] == "C1")
    assert c1["verdict"] == "fail" and c1["disputed"] and c1["agreement"] == 0.5 and len(c1["votes"]) == 2   # a tie is a fail
    assert vir["critical_disputes"] == ["B7"] and "disagreed" in vir["summary"]
    decision = publishing.decide(virality.to_json(vir, ALL_GATES_PASS), ALL_GATES_PASS)
    assert decision["status"] == "NEEDS_HUMAN_REVIEW" and any("B7" in r for r in decision["reasons"])


def test_with_three_judges_one_dissent_is_outvoted_not_escalated(env, tmp_path):
    cfg, _, _ = env
    cfg.settings["virality"]["judge_runs"] = 3
    vir = _score(cfg, tmp_path, VirLLM([_review("pass"), _review("pass"), _review("pass", C1="fail", B7="fail")]))
    c1 = next(i for i in vir["items"] if i["id"] == "C1")
    assert c1["verdict"] == "pass" and c1["disputed"] and not c1["contested"] and len(c1["votes"]) == 3   # 2-1: pass
    assert vir["critical_disputes"] == [] and "disagreed" in vir["summary"]                              # still reported
    assert publishing.decide(virality.to_json(vir, ALL_GATES_PASS), ALL_GATES_PASS)["status"] == "APPROVED"
    vir = _score(cfg, tmp_path, VirLLM([_review("pass"), _review("pass", B7="fail"), _review("pass", B7="fail")]))
    assert next(i for i in vir["items"] if i["id"] == "B7")["verdict"] == "fail"                         # 2-1 against: fail


def test_na_only_where_the_checklist_allows_it(env, tmp_path):
    cfg, _, _ = env
    vir = _score(cfg, tmp_path, VirLLM([_review("pass", C1="na")]))
    c1 = next(i for i in vir["items"] if i["id"] == "C1")
    assert c1["verdict"] == "fail" and "doesn't allow" in c1["reason"]
    pre = _score(cfg, tmp_path, VirLLM([lambda: _review_for(rendered=False)]), rendered=False)
    status = {i["id"]: i["status"] for i in pre["items"]}
    assert status["F6"] == "NOT_SCORED" and status["C1"] == "PASS" and pre["status"] == "PRELIMINARY"
    assert publishing.decide(virality.to_json(pre, ALL_GATES_PASS), ALL_GATES_PASS)["status"] == "NOT_SCORED"


def _review_for(rendered):
    from ytauto.schemas import ItemVerdict, ViralityReview
    return ViralityReview(summary="", items=[ItemVerdict(id=i["id"], verdict="pass", reason="r", fix="") for i in _items(rendered)])


def _vir_ok(**extra):
    return {"status": "SCORED", "rendered": True, "score": 95, "errors": [], "critical_disputes": [], "items": [], **extra}


@pytest.mark.parametrize("gates, vir, status", [
    ([{**g, "status": "FAIL"} if g["id"] == "facts" else g for g in ALL_GATES_PASS], _vir_ok(score=100), "BLOCKED"),
    ([{**g, "status": "NEEDS_HUMAN_REVIEW"} if g["id"] == "licences" else g for g in ALL_GATES_PASS], _vir_ok(), "NEEDS_HUMAN_REVIEW"),
    ([{**g, "status": "ERROR"} if g["id"] == "technical" else g for g in ALL_GATES_PASS], _vir_ok(), "EVALUATION_ERROR"),
    ([{**g, "status": "PENDING"} if g["id"] == "human_approval" else g for g in ALL_GATES_PASS], _vir_ok(score=100), "NEEDS_HUMAN_REVIEW"),
    ([{**g, "status": "WEIRD"} if g["id"] == "settings" else g for g in ALL_GATES_PASS], _vir_ok(), "BLOCKED"),
    (ALL_GATES_PASS, None, "NOT_SCORED"),
    (ALL_GATES_PASS, _vir_ok(rendered=False), "NOT_SCORED"),
    (ALL_GATES_PASS, _vir_ok(), "APPROVED"),
])
def test_one_publishing_rule_and_score_never_overrides_a_gate(gates, vir, status):
    assert publishing.decide(vir, gates)["status"] == status


def _claim(status, critical=True):
    from ytauto.schemas import VerifiedClaim
    return VerifiedClaim(id=1, where="line 0", line=0, claim="c", source_url="https://x.org", source_date="unknown",
                         excerpt="the source says so", status=status, confidence="high", critical=critical, problem="", fix="say less")


def _ctx(cfg, d, llm=None, shots=None, meta=None, quality=None, qa=None, vir=None, rendered=True, video=None):
    return virality.Ctx(cfg, llm or VirLLM(), _good(cfg), meta or {"titles": ["T"], "thumbnails": [], "description": ""},
                        qa or {"passed": True, "checks": []}, quality or {"items": []}, vir or {"items": []}, shots or [], d, rendered,
                        video if video is not None else {"id": 1, "idea": {}, "metadata": {}})


def test_facts_gate(env, tmp_path):
    from ytauto.schemas import ClaimVerification
    cfg, _, _ = env
    d = tmp_path / "v"
    _save_brief_at(d)
    for status, critical, expected in (("CONTRADICTED", False, "FAIL"), ("UNSUPPORTED", True, "NEEDS_HUMAN_REVIEW"),
                                       ("PARTIALLY_VERIFIED", True, "PASS"), ("VERIFIED", True, "PASS")):
        got = virality.gate_facts(_ctx(cfg, d, VirLLM(claims=ClaimVerification(claims=[_claim(status, critical)]))))
        assert got[0] == expected, (status, got)
    assert virality.gate_facts(_ctx(cfg, d, VirLLM(fail={"ClaimVerification"})))[0] == "ERROR"          # API failure
    assert "NOT_CHECKED" in virality.gate_facts(_ctx(cfg, tmp_path / "empty"))[1]                      # no evidence


def _save_brief_at(d):
    from ytauto.stages import brief
    brief.save(d, brief._fake({}))


def _registry(d, entries):
    (d / "_review").mkdir(parents=True, exist_ok=True)
    (d / "_review" / "assets.json").write_text(json.dumps(entries), encoding="utf-8")


def test_licences_come_from_recorded_sources_not_names(env, tmp_path, monkeypatch):
    cfg, _, _ = env
    d = tmp_path / "v"
    _registry(d, {"123": {"kind": "video", "provider": "Pixabay", "page": "https://pixabay.com/videos/x-123/", "file": "a.mp4"},
                  "nasa_9": {"kind": "video", "provider": "NASA", "page": "https://images.nasa.gov/x", "file": "n.mp4"},
                  "ai:line_001.mp4": {"kind": "ai_clip", "provider": "google_flow", "file": "line_001.mp4"}})
    ok = licensing.check_assets(cfg, [{"source_key": "123", "origin": "own"}, {"source_key": "ai:line_001.mp4", "origin": "ai_clip"},
                                      {"source_key": "", "origin": "graphic"}], d, "")
    assert [r["status"] for r in ok] == ["VERIFIED", "VERIFIED", "VERIFIED"] and ok[1]["kind"] == "ai_clip"
    assert licensing.check_assets(cfg, [{"source_key": "nasa_9", "origin": "own"}], d, "")[0]["status"] == "NEEDS_HUMAN_REVIEW"
    assert licensing.check_assets(cfg, [{"source_key": "pixabay.com/unknown", "origin": "own"}], d, "")[0]["status"] == "FAILED"
    cfg.settings["licensing"]["providers"]["pixabay"] = {**cfg.settings["licensing"]["providers"]["pixabay"], "attribution_required": True}
    _registry(d, {"123": {"kind": "video", "provider": "Pixabay", "page": "p", "file": "a", "credit": "Video by Ann on Pixabay"}})
    assert licensing.check_assets(cfg, [{"source_key": "123", "origin": "own"}], d, "no credits")[0]["status"] == "FAILED"
    assert licensing.check_assets(cfg, [{"source_key": "123", "origin": "own"}], d, "Video by Ann on Pixabay")[0]["status"] == "VERIFIED"
    cfg.settings["licensing"]["providers"]["pixabay"] = {**cfg.settings["licensing"]["providers"]["pixabay"], "commercial": False}
    assert licensing.check_assets(cfg, [{"source_key": "123", "origin": "own"}], d, "")[0]["status"] == "FAILED"


def test_every_music_track_needs_its_own_licence_entry(env, tmp_path, monkeypatch):
    cfg, _, _ = env
    d = tmp_path / "v"
    (d / "_review").mkdir(parents=True)
    (d / "_review" / "music.json").write_text(json.dumps({"track": "calm.mp3", "gain_db": -18}), encoding="utf-8")
    monkeypatch.setattr(licensing, "music_registry", lambda cfg: {})
    assert licensing.check_music(cfg, d, "", True)[0]["status"] == "FAILED"           # LICENSES.txt alone is not enough
    entry = {"source_url": "https://studio.youtube.com/x", "provider": "YouTube Audio Library", "license": "YT Audio Library",
             "commercial": True, "attribution_required": True, "attribution_text": "Calm by Someone"}
    monkeypatch.setattr(licensing, "music_registry", lambda cfg: {"calm.mp3": entry})
    assert licensing.check_music(cfg, d, "", True)[0]["status"] == "FAILED"           # attribution missing
    assert licensing.check_music(cfg, d, "Music: Calm by Someone", True)[0]["status"] == "VERIFIED"
    (d / "_review" / "music.json").write_text(json.dumps({"track": None}), encoding="utf-8")
    assert licensing.check_music(cfg, d, "", True) == []


def test_disclosure_follows_what_is_in_the_video(env, tmp_path):
    cfg, _, _ = env
    d = tmp_path / "v"
    up, rules = cfg.settings["upload"], cfg.settings["virality"]["disclosure"]
    up["contains_synthetic_media"] = False
    assert virality.gate_disclosure(_ctx(cfg, d, shots=[{"origin": "ai_clip", "source_key": "ai:x"}]))[0] == "FAIL"
    rules["ai_voice_requires"] = False
    assert virality.gate_disclosure(_ctx(cfg, d, shots=[{"origin": "own", "source_key": "1"}]))[0] == "PASS"   # not required
    rules["unclear_origins"] = ["graphic"]
    assert virality.gate_disclosure(_ctx(cfg, d, shots=[{"origin": "graphic", "source_key": ""}]))[0] == "NEEDS_HUMAN_REVIEW"
    up["contains_synthetic_media"] = True
    assert virality.gate_disclosure(_ctx(cfg, d, shots=[{"origin": "ai_clip", "source_key": "ai:x"}]))[0] == "PASS"


def _tech_vir(**ev):
    base = {"errors": [], "not_measured": [], "frames": [], "audio": {"integrated_lufs": -14, "true_peak_dbtp": -2, "problems": []},
            "picture": {"unexpected_black": [], "unexpected_freeze": []},
            "speech": {"lines": [{}] * 50, "missing": [], "timing": [], "repeated": [], "uncertain": []},
            "captions": {"cues": 100, "words": 400, "problems": []}}
    return {"items": [], "evidence": base | ev}


def test_technical_gate_uses_measurements(env, tmp_path):
    cfg, _, _ = env
    q = {"items": [{"id": i, "ok": True, "detail": ""} for i in ("A1", "A2", "A3", "P1", "P2")]}
    d = tmp_path / "v"
    assert virality.gate_technical(_ctx(cfg, d, quality=q, vir=_tech_vir()))[0] == "PASS"
    assert virality.gate_technical(_ctx(cfg, d, quality={"items": []}, vir=_tech_vir()))[0] == "NEEDS_HUMAN_REVIEW"   # missing QA evidence
    assert virality.gate_technical(_ctx(cfg, d, quality=q, vir=_tech_vir(), qa={"checks": [{"name": "loudness", "ok": False, "detail": "-20"}]}))[0] == "FAIL"
    caps = {"cues": 100, "words": 400, "mismatched_n": 2, "out_of_sync_n": 1, "worst_offset_s": 1.1, "uncovered_n": 2,
            "problems": ["2 caption(s) don't match the speech"]}
    assert virality.gate_technical(_ctx(cfg, d, quality=q, vir=_tech_vir(captions=caps)))[0] == "PASS"     # rare, small: noted
    assert "noted" in virality.gate_technical(_ctx(cfg, d, quality=q, vir=_tech_vir(captions=caps)))[1]
    assert virality.gate_technical(_ctx(cfg, d, quality=q, vir=_tech_vir(captions=caps | {"mismatched_n": 9})))[0] == "FAIL"
    assert virality.gate_technical(_ctx(cfg, d, quality=q, vir=_tech_vir(captions=caps | {"worst_offset_s": 3.0})))[0] == "FAIL"
    assert virality.gate_technical(_ctx(cfg, d, quality=q, vir=_tech_vir(speech={"lines": [{}] * 50, "missing": [{"line": 3, "match": 0.1}],
                                                                               "timing": [], "repeated": [], "uncertain": []})))[0] == "FAIL"
    no_asr = _tech_vir(speech=None, captions=None, not_measured=["speech recognition is not installed"])
    assert virality.gate_technical(_ctx(cfg, d, quality=q, vir=no_asr))[0] == "NEEDS_HUMAN_REVIEW"
    assert virality.gate_technical(_ctx(cfg, d, quality=q, vir=_tech_vir(audio=None)))[0] == "ERROR"
    assert virality.gate_technical(_ctx(cfg, d, quality=q, vir=_tech_vir(), rendered=False))[0] == "PENDING"


def _approvable(cfg, db, tmp_path, gates=None, vir_extra=None):
    """A READY_FOR_REVIEW video with a render on disk and a stored evaluation of that render."""
    vid = db.create_video(Status.READY_FOR_REVIEW, pillar="p", title="t", premise="p", idea={})
    d = cfg.video_dir(vid)
    d.mkdir(parents=True, exist_ok=True)
    (d / "final.mp4").write_bytes(b"render one")
    (d / "captions.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n", encoding="utf-8")
    (d / "thumb_1.jpg").write_bytes(b"jpg")
    gates = gates or [g | {"status": "PENDING"} if g["id"] == "human_approval" else g for g in ALL_GATES_PASS]
    vir = _vir_ok(render_id=publishing.render_id(d), checklist_version=virality.load_checklist()["version"], **(vir_extra or {}))
    db.update(vid, metadata={"titles": ["T1", "T2"], "thumbnails": ["thumb_1.jpg"], "description": "d", "tags": ["a"],
                             "chosen_title": 0, "chosen_thumbnail": 0, "virality": virality.to_json(vir, gates)})
    return vid, d


def test_approval_is_recorded_verified_and_invalidated_by_changes(env, tmp_path):
    cfg, db, _ = env
    live = dataclasses.replace(cfg, dry_run=False)
    vid, d = _approvable(live, db, tmp_path)
    v = db.get(vid)
    assert publishing.approval_gate(live, v, d)["status"] == "PENDING"
    with pytest.raises(publishing.PublishBlocked):
        publishing.require_publishable(live, v)                                     # no approval: blocked
    approvals.approve(db, vid, "cli", cfg=live)
    v = db.get(vid)
    assert v["status"] == Status.FINAL_APPROVED and v["metadata"]["approval"]["render_id"] == publishing.render_id(d)
    assert publishing.require_publishable(live, v)["status"] == "APPROVED"
    for change in ("title", "render"):
        w = json.loads(json.dumps(v))
        if change == "title":
            w["metadata"]["chosen_title"] = 1
        else:
            (d / "final.mp4").write_bytes(b"render two")
        assert publishing.approval_gate(live, w, d)["status"] == "FAIL" or change == "render"
        with pytest.raises(publishing.PublishBlocked):
            publishing.require_publishable(live, w)
    other = json.loads(json.dumps(v))
    other["metadata"]["approval"]["video_id"] = 999
    assert publishing.approval_gate(live, other, d)["status"] == "FAIL"


def test_approval_is_refused_when_a_gate_failed(env, tmp_path):
    cfg, db, _ = env
    live = dataclasses.replace(cfg, dry_run=False)
    failing = [g | {"status": "FAIL", "evidence": "unknown licence"} if g["id"] == "licences" else
               (g | {"status": "PENDING"} if g["id"] == "human_approval" else g) for g in ALL_GATES_PASS]
    vid, _ = _approvable(live, db, tmp_path, failing)
    with pytest.raises(ValueError, match="can't be approved"):
        approvals.approve(db, vid, "cli", cfg=live)
    assert db.get(vid)["status"] == Status.READY_FOR_REVIEW


@pytest.mark.parametrize("case", ["no_evaluation", "failed_gate", "incomplete", "llm_error", "no_approval", "unknown_licence", "changed"])
def test_upload_itself_refuses_unless_approved(env, tmp_path, case):
    from ytauto.stages import upload
    cfg, db, _ = env
    live = dataclasses.replace(cfg, dry_run=False)
    gates = [g | {"status": "PENDING"} if g["id"] == "human_approval" else g for g in ALL_GATES_PASS]
    vid, d = _approvable(live, db, tmp_path, gates)
    approvals.approve(db, vid, "cli", cfg=live)
    v = db.get(vid)
    meta = v["metadata"]
    status = {"failed_gate": "FAIL", "incomplete": "NEEDS_HUMAN_REVIEW", "unknown_licence": "NEEDS_HUMAN_REVIEW"}.get(case)
    if status:
        meta["virality"]["gates"] = [g | {"status": status} if g["id"] == ("licences" if case == "unknown_licence" else "technical") else g
                                     for g in meta["virality"]["gates"]]
    if case == "no_evaluation":
        meta.pop("virality")
    if case == "llm_error":
        meta["virality"]["status"] = "EVALUATION_ERROR"
    if case == "no_approval":
        meta.pop("approval")
    if case == "changed":
        (d / "thumb_1.jpg").write_bytes(b"another thumbnail")
    with pytest.raises(publishing.PublishBlocked):
        upload.upload(live, {**v, "metadata": meta}, d)
    with pytest.raises(publishing.PublishBlocked):
        upload.upload_short(live, {"title": "s", "hashtags": [], "file": "short.mp4"}, d, "yt1", "2026-11-09T15:00:00Z", {**v, "metadata": meta})


def test_blocked_publish_goes_back_for_review_not_retried(env, tmp_path):
    cfg, db, _ = env
    live = dataclasses.replace(cfg, dry_run=False)
    vid, _ = _approvable(live, db, tmp_path)
    db.set_status(vid, Status.FINAL_APPROVED, "forced, without an approval record")
    with pytest.raises(publishing.PublishBlocked):
        pipeline.publish(live, db, db.get(vid))
    assert db.get(vid)["status"] == Status.READY_FOR_REVIEW and db.get(vid)["youtube_id"] is None


def test_frame_sampling_is_safe_and_covers_open_and_end(env):
    cfg, _, _ = env
    assert evidence.sample_times(0, [], cfg) == [] and evidence.sample_times(float("nan"), [], cfg) == []
    short = evidence.sample_times(3.0, [0, 1.0], cfg)
    ts = [t for t, _ in short]
    assert ts == sorted(ts) and all(0 <= t <= 2.95 for t in ts) and all(b - a >= 0.25 for a, b in zip(ts, ts[1:]))
    long = evidence.sample_times(600.0, [i * 4.0 for i in range(150)], cfg, anomalies=[300.0])
    kinds = {k for _, k in long}
    assert {"opening", "ending", "body", "anomaly"} <= kinds and len(long) <= cfg.settings["virality"]["evidence"]["max_frames"]
    assert max(t for t, _ in long) <= 599.95 and any(t > 590 for t, k in long if k == "ending")


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_failed_frame_grabs_are_errors_and_old_evidence_is_cleared(env, tmp_path):
    cfg, _, _ = env
    d = tmp_path / "v"
    old = evidence.fresh_dir(d, "render")
    (old / "frame_000.jpg").write_bytes(b"stale")
    new = evidence.fresh_dir(d, "render")
    assert not old.exists() and new.exists()
    frames, errors = evidence.grab_frames(d / "nothing.mp4", [(1.0, "opening")], new)
    assert frames == [] and errors and not (new / "frame_000.jpg").exists()
    ev = evidence.collect(cfg, d, _good(cfg), {"lines": []}, [], rendered=True)
    assert "final.mp4 is missing" in ev["errors"]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_black_and_frozen_frames_and_silences_are_measured(env, tmp_path):
    from ytauto.media_tools import ffmpeg
    cfg, _, _ = env
    d = tmp_path / "v"
    d.mkdir()
    size = "size=320x240:rate=25"
    ffmpeg("-f", "lavfi", "-i", f"testsrc={size}:duration=3", "-f", "lavfi", "-i", f"color=black:{size}:duration=1.5",
           "-f", "lavfi", "-i", f"color=red:{size}:duration=4", "-f", "lavfi", "-i", f"testsrc={size}:duration=3",
           "-f", "lavfi", "-i", "sine=frequency=300:duration=4", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono:d=3",
           "-f", "lavfi", "-i", "sine=frequency=300:duration=4.5",
           "-filter_complex", "[0:v][1:v][2:v][3:v]concat=n=4:v=1:a=0[v];[4:a][5:a][6:a]concat=n=3:v=0:a=1[a]",
           "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(d / "final.mp4"))
    shots = [{"duration": 3, "clip": {}, "origin": "own"}, {"duration": 1.5, "clip": {}, "origin": "own"},
             {"duration": 4, "clip": {}, "origin": "own"}, {"duration": 3, "clip": {}, "origin": "own"}]
    pic = evidence.classify_picture(evidence.scan_video(d / "final.mp4", cfg), shots, 11.5, cfg)
    assert any(2.8 < b["start"] < 3.3 for b in pic["unexpected_black"])
    assert any(f["why"] == "a moving clip froze" for f in pic["unexpected_freeze"])
    still = [dict(s) for s in shots]
    still[2] = {"duration": 4, "still": "graphic:1", "origin": "graphic"}
    held = evidence.classify_picture(evidence.scan_video(d / "final.mp4", cfg), still, 11.5, cfg)
    assert any(f["intended"] for f in held["freeze"])                    # a held graphic under the limit is fine
    a = evidence.audio_measure(d / "final.mp4", cfg, d, {"lines": []})
    assert a["integrated_lufs"] < 0 and any(3.5 < g["start"] < 4.5 for g in a["gaps"]) and a["problems"]


def test_speech_and_captions_are_compared_with_the_script(env, tmp_path):
    cfg, _, _ = env
    s = _good(cfg)
    lines = s.lines()
    timings = {"lines": [{"index": i, "start": i * 5.0, "end": i * 5.0 + 4} for i in range(len(lines))]}
    words = []
    for i, l in enumerate(lines):
        if i == 2:
            continue   # line 2 was never spoken
        for k, w in enumerate(l.narration.split()):
            words.append({"w": w, "start": i * 5.0 + k * 0.1, "end": i * 5.0 + k * 0.1 + 0.08})
    report = evidence.compare_narration(cfg, s, timings, words)
    assert [r["line"] for r in report["missing"]] == [2] and all(r["status"] == "ok" for r in report["lines"] if r["line"] != 2)
    srt = tmp_path / "captions.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nWhy does it vanish?\n\n2\n00:00:05,000 --> 00:00:06,000\ncompletely different words\n",
                   encoding="utf-8")
    cap = evidence.compare_captions(cfg, srt, words)
    assert len(cap["mismatched"]) == 1 and cap["mismatched"][0]["start"] == 5.0 and cap["problems"]
    assert evidence.compare_captions(cfg, tmp_path / "none.srt", words)["problems"] == ["captions.srt is missing"]


def test_no_speech_recogniser_means_not_verified(env, tmp_path, monkeypatch):
    import builtins
    cfg, _, _ = env
    real = builtins.__import__

    def no_whisper(name, *a, **k):
        if name == "faster_whisper":
            raise ImportError(name)
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_whisper)
    with pytest.raises(evidence.TranscriptUnavailable):
        evidence.transcribe(tmp_path / "final.mp4", cfg)


def test_packaging_sheet_checks_the_chosen_indexes_and_files(env, tmp_path):
    from PIL import Image
    cfg, _, _ = env
    d = tmp_path / "v"
    d.mkdir()
    Image.new("RGB", (1280, 720), (200, 0, 0)).save(d / "thumb_1.jpg")
    path, problems = virality.packaging_sheet({"titles": ["A"], "thumbnails": ["thumb_1.jpg", "thumb_2.jpg"], "chosen_title": 3,
                                               "chosen_thumbnail": 0}, d, d)
    assert path.exists() and any("chosen title 3" in p for p in problems) and any("thumb_2.jpg is missing" in p for p in problems)
    assert virality.packaging_sheet({"titles": [], "thumbnails": []}, d, d)[0] is None


def test_rescore_refuses_incomplete_records_and_keeps_the_status(env, tmp_path):
    cfg, db, llm = env
    vid = db.create_video(Status.SCHEDULED, pillar="p", title="t", premise="p", idea={})
    with pytest.raises(ValueError, match="final.mp4 is missing"):
        virality.rescore(cfg, db, llm, vid)
    d = cfg.video_dir(vid)
    d.mkdir(parents=True, exist_ok=True)
    (d / "final.mp4").write_bytes(b"x")
    s = _good(cfg)
    timings = {"duration": 10, "lines": [{"index": i, "start": i, "end": i + 1} for i in range(len(s.lines()))], "words": []}
    db.update(vid, script=s.model_dump(), timings=timings, metadata={"titles": ["T"], "thumbnails": ["t.jpg"]})
    (d / "_review").mkdir()
    (d / "_review" / "shots.json").write_text(json.dumps([{"shot": 0, "line": 0}]), encoding="utf-8")
    with pytest.raises(ValueError, match="storyboard has"):
        virality.rescore(cfg, db, llm, vid)
    assert db.get(vid)["status"] == Status.SCHEDULED


def test_scores_stay_independent_of_post_publish_analytics():
    import inspect
    src = inspect.getsource(virality).replace("analytics.py", "")
    assert "import analytics" not in src and "analytics." not in src and "metrics(" not in src



# ---------------------------------------------------------------- niche configuration (config/niche.yaml, ytauto/niche.py)

import copy

import yaml

from ytauto import niche as niche_mod


def _niche_raw():
    return yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "niche.yaml").read_text(encoding="utf-8"))


def test_brand_is_exact_everywhere(env):
    cfg, _, _ = env
    n = cfg.niche
    assert (n["channel_name"], n["channel_handle"], n["tagline"]) == ("Spark and Proof", "@SparkAndProof", "Science, explained with evidence.")
    assert n["signature_outro"] == ("This was Spark and Proof, where every claim comes with its source. "
                                    "Subscribe for more stories like this.")
    root = Path(__file__).resolve().parents[1]
    for f in [*(root / "ytauto").rglob("*.py"), *(root / "config").glob("*.yaml"), root / "README.md"]:
        used = [l for l in f.read_text(encoding="utf-8").splitlines() if "Spark & Proof" in l and "never" not in l.lower()]
        assert not used, (f, used)                                  # only ever mentioned as the form never to use
    assert niche_mod.brand_problems(n, "Watch Spark & Proof") and niche_mod.brand_problems(n, "Spark And Proof rocks")
    assert niche_mod.brand_problems(n, "follow @sparkandproof") and not niche_mod.brand_problems(n, "Spark and Proof, @SparkAndProof")


def test_four_pillars_with_fixed_shares(env):
    cfg, _, _ = env
    pillars = cfg.niche["pillars"]
    assert list(pillars) == list(niche_mod.PILLARS)
    assert [pillars[p]["share"] for p in niche_mod.PILLARS] == [0.30, 0.30, 0.20, 0.20]
    assert abs(sum(p["share"] for p in pillars.values()) - 1.0) < 1e-9


@pytest.mark.parametrize("question, pillar", [
    ("How does an AI model learn?", "ai_and_future"),
    ("How does GPS calculate your position?", "how_it_works"),
    ("Scientists discover a new material", "science_breakthroughs"),
    ("What happens inside the Sun?", "space_and_earth"),
    ("How does a semiconductor chip work?", "how_it_works"),
    ("A new discovery about Mars", "space_and_earth"),
])
def test_overlapping_topics_get_one_primary_pillar(env, question, pillar):
    cfg, _, _ = env
    assert niche_mod.classify(cfg.niche, question) == pillar


def test_idea_pillar_is_one_valid_pillar(env):
    from ytauto.schemas import IdeaProposal
    from ytauto.stages import ideas
    cfg, _, _ = env
    base = dict(working_title="t", premise="p", why_it_will_perform="w", thumbnail_concept="c", signal_video_ids=[])
    ok, note = ideas.primary_pillar(cfg, IdeaProposal(pillar="how_it_works", central_question="How does an AI model learn?", **base))
    assert ok == "how_it_works" and "ai_and_future" in note                 # the planner decides; disagreement is noted
    fixed, _ = ideas.primary_pillar(cfg, IdeaProposal(pillar="space", central_question="What happens inside the Sun?", **base))
    assert fixed == "space_and_earth"
    assert ideas.primary_pillar(cfg, IdeaProposal(pillar="cooking", central_question="Best pasta?", **base))[0] is None


def test_distribution_counts_published_videos_only(env):
    cfg, db, _ = env
    for i in range(8):
        vid = db.create_video(Status.SCHEDULED, pillar="how_it_works" if i < 6 else "ai_and_future", title=f"v{i}", premise="", idea={})
        db.update(vid, youtube_id=f"yt{i}", publish_at=f"2026-10-{10 + i}T15:00:00Z")
    db.create_video(Status.REJECTED, pillar="space_and_earth", title="r", premise="", idea={})
    db.create_video(Status.IDEA_PROPOSED, pillar="space_and_earth", title="i", premise="", idea={})
    db.create_video(Status.SCHEDULED, pillar="space_and_earth", title="never uploaded", premise="", idea={})
    mix = niche_mod.distribution(cfg, db)
    assert mix["published"] == 8 and mix["pillars"]["space_and_earth"]["count"] == 0
    assert mix["pillars"]["how_it_works"]["status"] == "over" and mix["pillars"]["space_and_earth"]["status"] == "under"
    cfg.niche["pillar_distribution"]["min_sample"] = 20
    assert {r["status"] for r in niche_mod.distribution(cfg, db)["pillars"].values()} == {"too few videos"}


def _evaluation(cfg, **scores):
    from ytauto.schemas import TopicCriterion, TopicEvaluation
    return TopicEvaluation(idea=0, research_found="Nature 2026 study", scores=[
        TopicCriterion(criterion=k, score=scores.get(k, 8), reason="r", evidence="signal abc") for k in niche_mod.DEFAULTS["topic_scoring"]["criteria"]])


def _idea(**kw):
    from ytauto.schemas import IdeaProposal
    return IdeaProposal(**({"pillar": "how_it_works", "working_title": "How GPS finds you", "premise": "p", "why_it_will_perform": "w",
                            "thumbnail_concept": "c", "signal_video_ids": ["abc"], "central_question": "How does GPS find you?"} | kw))


def test_topic_score_weights_evidence_and_balance(env):
    from ytauto.stages import topics
    cfg, _, _ = env
    assert topics.total(cfg, _evaluation(cfg)) == 80 and topics.total(cfg, _evaluation(cfg, audience_curiosity=10)) == 84
    good = topics.verdict(cfg, _evaluation(cfg), _idea())
    assert good["recommended"] and good["score"] == 80 and all(c["reason"] and c["evidence"] for c in good["criteria"])
    viral = topics.verdict(cfg, _evaluation(cfg, audience_curiosity=10, research_credibility=2), _idea())
    assert not viral["recommended"] and any("needs_research" in f for f in viral["flags"])       # popular but weakly sourced
    bare = topics.verdict(cfg, _evaluation(cfg), _idea(signal_video_ids=[]).model_copy())
    bare_ev = _evaluation(cfg)
    bare_ev.research_found = "none found"
    assert not topics.verdict(cfg, bare_ev, _idea(signal_video_ids=[]))["recommended"] and bare["recommended"]
    boosted = topics.verdict(cfg, _evaluation(cfg), _idea(), gap=0.3)
    assert boosted["balance_bonus"] == cfg.niche["topic_scoring"]["balance_bonus"] and boosted["score"] == 80
    assert topics.verdict(cfg, _evaluation(cfg, research_credibility=1), _idea(), gap=0.3)["balance_bonus"] == 0
    assert topics.problems(cfg, _evaluation(cfg, novelty=14))


def test_topic_score_never_reads_market_research():
    import ast
    import inspect
    from ytauto.stages import ideas, topics
    for mod in (topics, ideas, scorer):
        tree = ast.parse(inspect.getsource(mod))
        docs = {id(n.body[0].value) for n in ast.walk(tree)
                if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and n.body and isinstance(n.body[0], ast.Expr)}
        used = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]
        used += [n.id for n in ast.walk(tree) if isinstance(n, ast.Name)] + [n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)]
        assert not [u for u in used if "market_research" in u or "rpm" in u.lower().split("_")], mod.__name__


def test_duplicate_topics_are_caught():
    from ytauto.stages import topics
    existing = ["What Eats an Alligator 2,000 Metres Down?", "How GPS Really Finds You"]
    assert topics.duplicate_of("What eats an alligator 2000 metres down", "", existing)
    assert topics.duplicate_of("The deep-sea alligator experiment", "What eats an alligator two kilometres down?", existing)
    assert topics.duplicate_of("Why the Sun's corona is hotter than its surface", "", existing) is None


def test_hook_matches_the_narration_pace(env):
    cfg, _, _ = env
    w = niche_mod.word_targets(cfg)
    assert (w["hook_target"], w["hook_max"], w["min"], w["target"], w["max"]) == (36, 40, 1015, 1305, 1740)   # 7-9-12 minutes at 145 wpm
    raw = niche_mod.normalize(_niche_raw())
    raw["format"]["hook_max_words"] = 45
    assert any("hook_max_words 45" in p for p in niche_mod.problems(raw))


def test_measured_pace_replaces_the_estimate(env):
    cfg, _, _ = env
    assert niche_mod.measured_wpm(cfg) is None
    timings = {"duration": 64.0, "intro": {"seconds": 4.0}}
    niche_mod.record_pace(cfg, 1, 150, timings)
    assert niche_mod.measured_wpm(cfg) is None                      # one video is not enough
    niche_mod.record_pace(cfg, 2, 140, timings)
    assert niche_mod.measured_wpm(cfg) == 145.0 and niche_mod.word_targets(cfg)["measured"]


def test_storytelling_is_flexible_but_keeps_spark_proof_and_outro(env):
    cfg, _, _ = env
    outro = cfg.niche["signature_outro"]
    free_middle = _script([("The Spark", [("Why does it vanish?", "")]), ("A detour", [("x " * 30, "")]),
                           ("Anything goes", [("y " * 30, "")]), ("The Proof", [("z " * 30, ""), (outro, "")])])
    assert not [m for m in scorer.blocking_structure(cfg, free_middle)]          # no fixed middle structure
    no_spark = free_middle.model_copy(deep=True)
    no_spark.sections[0].heading = "Intro"
    assert any("The Spark" in m for m in scorer.blocking_structure(cfg, no_spark))
    no_outro = free_middle.model_copy(deep=True)
    no_outro.sections[-1].lines = no_outro.sections[-1].lines[:-1]
    assert any("outro" in m for m in scorer.blocking_structure(cfg, no_outro))
    early_cta = free_middle.model_copy(deep=True)
    early_cta.sections[1].lines[0].narration = "Subscribe now before we explain the result."
    assert any("subscribe ask belongs only in the outro" in m for m in scorer.blocking_structure(cfg, early_cta))
    long_hook = free_middle.model_copy(deep=True)
    long_hook.sections[0].lines[0].narration = "word " * 41
    assert any("Hook is 41 words" in m for m in scorer.validate(cfg, long_hook))


def test_uncertain_evidence_must_be_said_aloud():
    assert niche_mod.uncertainty_problems(["preliminary_finding"], "The study proved it works.")
    assert not niche_mod.uncertainty_problems(["preliminary_finding"], "An early study suggests it may work.")
    assert not niche_mod.uncertainty_problems(["established_fact"], "It works.")


def test_brief_claims_need_sources_levels_and_limitations(env):
    from ytauto.stages import brief
    cfg, _, llm = env
    b = brief.make(cfg, llm, {"pillar": "how_it_works", "title": "t", "premise": "p", "idea": {}})
    assert brief.problems(b) == []
    bad = b.model_copy(deep=True)
    bad.claims[0].evidence_level = "vibes"
    bad.claims[0].source = "example.com/fake"
    assert any("unknown evidence level" in p for p in brief.problems(bad)) and any("placeholder" in p for p in brief.problems(bad))
    pre = b.model_copy(deep=True)
    pre.claims[0].source = "Smith et al., arXiv:2601.01234, https://arxiv.org/abs/2601.01234"
    pre.claims[0].evidence_level = "preliminary_finding"
    out = brief.problems(pre)
    assert any("preprints" in p for p in out) and any("no limitations beat" in p for p in out)   # conflicting/thin evidence kept visible


def test_sources_are_classified_and_fakes_rejected():
    assert niche_mod.source_type("https://www.nature.com/articles/s41586-026-0001") == "peer_reviewed_research"
    assert niche_mod.source_type("https://arxiv.org/abs/2601.01234") == "preprint"
    assert niche_mod.source_type("NASA, https://science.nasa.gov/sun/") == "official_scientific_agencies"
    assert niche_mod.source_type("Quanta Magazine, https://www.quantamagazine.org/x") == "reputable_scientific_publications"
    assert niche_mod.source_problems(["", "https://example.com/study", "a paper"]) and len(niche_mod.source_problems(
        ["", "https://example.com/study", "a paper"])) == 3
    assert not niche_mod.source_problems(["McClain et al., 'Alligator falls', PeerJ 2019, https://doi.org/10.7717/peerj.7225"])


def test_preprints_must_be_called_preprints(env):
    cfg, _, _ = env
    outro = cfg.niche["signature_outro"]
    s = _script([("The Spark", [("Why?", "")]), ("A", [("x " * 30, "")]), ("B", [("y " * 30, "")]),
                 ("The Proof", [("z " * 30, ""), (outro, "")])])
    s.sources[0] = "Lee et al., bioRxiv 2026, https://www.biorxiv.org/content/10.1101/2026.01.01.000001"
    assert any("preprint" in m for m in scorer.blocking_structure(cfg, s))
    s.sections[2].lines[0].narration = "The study is a preprint: it has not yet been peer-reviewed."
    assert not any("preprint" in m for m in scorer.blocking_structure(cfg, s))


def test_claims_worded_beyond_their_evidence_block(env):
    from ytauto.schemas import VerifiedClaim
    cfg, _, _ = env

    def c(**kw):
        return VerifiedClaim(**({"id": 1, "where": "line 3", "line": 3, "claim": "It cures it", "source_url": "u", "source_date": "",
                                 "excerpt": "e", "status": "VERIFIED", "confidence": "high", "critical": True, "problem": "",
                                 "fix": "An early study found...", "evidence_level": "preliminary_finding", "wording_ok": False} | kw))
    assert any("as certain" in x for x in scorer.fact_blocks([c()]))
    assert not scorer.fact_blocks([c(wording_ok=True)]) and scorer.fact_fixes([c(critical=False)])
    sensitive = c(status="PARTIALLY_VERIFIED", wording_ok=True, claim="The drug slows the disease in mice")
    assert any("sensitive" in x for x in scorer.fact_blocks([sensitive], cfg.niche))


@pytest.mark.parametrize("text, flagged", [
    ("This video explains how a clinical trial works and why the drug's mechanism is promising.", []),
    ("Researchers tested whether the new drug slows the disease; the results are early.", []),
    ("You should start taking vitamin D supplements every morning.", ["personalized medical advice"]),
    ("This is a proven cure for cancer.", ["unsupported health claims"]),
    ("You should invest in quantum computing stocks now.", ["investment advice"]),
    ("Candidate X will win the 2028 election.", ["election predictions"]),
    ("SHOCKING: the Sun is dying", ["fear-based clickbait"]),
])
def test_editorial_red_lines(text, flagged):
    assert niche_mod.red_lines(text) == flagged


def test_scripts_with_red_lines_or_fake_citations_are_blocked(env):
    cfg, _, _ = env
    outro = cfg.niche["signature_outro"]
    s = _script([("The Spark", [("Why?", "")]), ("A", [("You should start taking melatonin pills nightly.", "")]),
                 ("B", [("y " * 30, "")]), ("The Proof", [("z " * 30, ""), (outro, "")])])
    blocked = " ".join(scorer.blocking_structure(cfg, s))
    assert "personalized medical advice" in blocked
    s.sections[1].lines[0].narration = "x " * 30
    s.sources = ["https://example.com/made-up", *s.sources[1:]]
    assert any("placeholder" in m for m in scorer.blocking_structure(cfg, s))


@pytest.mark.parametrize("edit, expected", [
    (lambda n: n.update(channel_name="Spark & Proof"), "channel_name must be"),
    (lambda n: n.update(channel_handle="@sparkandproof"), "channel_handle must be"),
    (lambda n: n["pillars"]["how_it_works"].update(share=0.5), "sum to 1.200"),
    (lambda n: n["pillars"].pop("ai_and_future"), "pillars must be exactly"),
    (lambda n: n["format"].update(min_minutes=20), "min_minutes <= target_minutes"),
    (lambda n: n["format"].update(words_per_minute=0), "positive numbers"),
    (lambda n: n["evidence_levels"].pop("future_speculation"), "evidence_levels must be exactly"),
    (lambda n: n["research"]["source_hierarchy"].append("blogs"), "unknown source type 'blogs'"),
    (lambda n: n.update(banned_topics=[]), "banned_topics"),
    (lambda n: n["market_research"].update(usage="topic_scoring"), "business_planning_only"),
    (lambda n: n["market_research"].update(report_date="October"), "YYYY-MM"),
    (lambda n: n["topic_scoring"]["criteria"]["novelty"].update(weight=50), "sum to 135"),
    (lambda n: n["pillar_distribution"].update(allow_performance_adjustments=True), "must stay false"),
])
def test_invalid_niche_values_are_rejected(edit, expected):
    n = niche_mod.normalize(copy.deepcopy(_niche_raw()))
    assert niche_mod.problems(n) == []
    edit(n)
    assert any(expected in p for p in niche_mod.problems(n)), niche_mod.problems(n)


def test_legacy_niche_file_still_loads():
    legacy = {"channel_name": "Spark and Proof", "tagline": "Science, explained with evidence.", "language": "en",
              "signature_outro": "This was Spark and Proof, where every claim comes with its source.\nSubscribe for more stories like this.\n",
              "audience": "Curious non-specialists.\n", "tone": "A documentary storyteller.",
              "pillars": {p: {"share": s, "brief": "b", "search_terms": ["x"]} for p, s in zip(niche_mod.PILLARS, (0.3, 0.3, 0.2, 0.2))},
              "format": {"target_minutes": 14, "words_per_minute": 145, "hook_max_words": 45, "avoid": []},
              "banned_topics": ["investment advice"]}
    n = niche_mod.normalize(legacy)
    assert niche_mod.problems(n) == []
    assert n["signature_outro"].endswith("stories like this.") and "\n" not in n["signature_outro"]
    assert niche_mod.audience_text(n) == "Curious non-specialists." and n["channel_handle"] == "@SparkAndProof"
    assert n["storytelling"]["first_heading"] == "The Spark" and n["shorts"]["enabled"]


def test_market_research_is_kept_as_unverified_context(env):
    cfg, _, _ = env
    m = cfg.niche["market_research"]
    assert m["verified"] is False and m["usage"] == "business_planning_only" and m["reported_median_rpm_usd"] == 10.22


def test_prompts_are_built_from_the_niche_config(env):
    from ytauto.stages import script as st
    cfg, _, _ = env
    system = st._system(cfg)
    for must in ("@SparkAndProof", "Curious adults", "turning_point", "An early study found", "personalized medical advice",
                 "Science, explained with evidence."):
        assert must in system, must
    cfg.niche["audience"]["primary"]["description"] = "Lighthouse keepers who love tides."
    assert "Lighthouse keepers" in st._system(cfg)


def test_ideas_flow_with_topic_scores_and_one_pillar(env):
    cfg, db, llm = env
    ids = ideas.propose(cfg, db, llm)
    assert ids
    for i in ids:
        v = db.get(i)
        assert v["pillar"] in niche_mod.PILLARS and v["idea"]["topic_score"]["score"] is not None
        assert v["idea"]["central_question"] and "not a prediction" in v["idea"]["topic_score"]["note"].lower()



# ---------------------------------------------------------------- thumbnail concepts (stages/thumbnail_plan.py)

from ytauto.stages import thumbnail_plan as tp


def _plan(cfg, **override):
    plan = tp._fake(cfg, _good(cfg))
    for k, v in override.items():
        setattr(plan, k, v)
    return plan


def test_concept_score_is_weighted_and_banded(env):
    cfg, _, _ = env
    c = tp._fake(cfg, _good(cfg)).concepts[0]
    for x in c.scores:
        x.score = 10
    assert tp.weighted(cfg, c) == 100 and tp.band(cfg, 100).startswith("exceptional")
    for x in c.scores:
        x.score = 10 if x.criterion == "curiosity" else 5
    assert tp.weighted(cfg, c) == 60.0 and tp.band(cfg, 59.9).startswith("reject")


def test_plans_need_five_distinct_scored_concepts(env):
    cfg, _, _ = env
    assert tp.plan_problems(cfg, _plan(cfg)) == []
    few = _plan(cfg)
    few.concepts = few.concepts[:3]
    assert any("need 5" in x for x in tp.plan_problems(cfg, few))
    same = _plan(cfg)
    for c in same.concepts:
        c.approach, c.central_idea = "mystery", "A glowing cable on the seabed under a ship"
    out = tp.plan_problems(cfg, same)
    assert any("approaches" in x for x in out) and any("near-duplicate" in x for x in out)
    unscored = _plan(cfg)
    unscored.concepts[0].scores = unscored.concepts[0].scores[:-1]
    assert any("not scored" in x for x in tp.plan_problems(cfg, unscored))


def test_misleading_wordy_or_title_repeating_concepts_are_rejected(env):
    cfg, _, _ = env
    titles = ["How Does the Internet Travel Across the Ocean?"]
    plan = _plan(cfg)
    plan.concepts[0].misleading, plan.concepts[0].accuracy_note = True, "shows a cable the video says doesn't exist"
    plan.concepts[1].text = "THE INTERNET OCEAN"
    plan.concepts[2].text = "ONE TWO THREE FOUR FIVE"
    plan.concepts[3].text = "SHOCKING"
    plan.concepts[4].supported_by_lines = [999]
    for c in plan.concepts:
        for x in c.scores:
            x.score = 10                          # a perfect score never overrides accuracy
    r = tp.select(cfg, plan, titles, len(_good(cfg).lines()))
    reasons = [" ".join(c["problems"]) for c in r["concepts"]]
    assert "misleading" in reasons[0] and "repeats the title" in reasons[1] and "words" in reasons[2]
    assert "red line" in reasons[3] and "script lines" in reasons[4]
    assert r["recommended"] is None and r["status"] == "needs_rethink"


def test_recommendation_and_ab_alternatives_differ(env):
    cfg, _, _ = env
    r = tp.select(cfg, _plan(cfg), ["A title"], len(_good(cfg).lines()))
    picks = tp.chosen_concepts(r)
    assert r["status"] == "ok" and len(r["ab"]) == 2 and len(picks) == 3
    assert len({c["approach"] for c in picks}) == 3 and picks[0]["score"] == max(c["score"] for c in r["concepts"] if c["eligible"])
    assert "not ctr predictions" in r["note"].lower()


def test_plan_is_cached_and_reported(env, tmp_path):
    cfg, _, llm = env
    d = tmp_path / "v"
    first = tp.ensure(cfg, llm, _good(cfg), ["A title"], d)
    assert (d / "thumbnail_plan.md").exists() and first["recommended"] is not None
    report = (d / "thumbnail_plan.md").read_text(encoding="utf-8")
    for must in ("Central curiosity", "Strongest visual reveal", "Image prompt", "Negative prompt", "A/B test", "Test & Compare"):
        assert must in report, must
    calls = []

    class Count:
        def parse(self, **k):
            calls.append(1)
            return k["fake"]()
    tp.ensure(cfg, Count(), _good(cfg), ["A title"], d)
    assert calls == []                                              # same script and titles: no new call
    tp.ensure(cfg, Count(), _good(cfg), ["Another title"], d)
    assert calls == [1]


def test_plan_errors_are_reported_not_hidden(env, tmp_path):
    cfg, _, _ = env
    r = tp.ensure(cfg, StubLLM(fail={"ThumbPlan"}), _good(cfg), ["T"], tmp_path / "v")
    assert r["status"] == "error" and tp.chosen_concepts(r) == []
    assert "Not planned" in (tmp_path / "v" / "thumbnail_plan.md").read_text(encoding="utf-8")


def test_mobile_check_measures_text_size_and_background(env, tmp_path):
    from PIL import Image
    dark, bright = tmp_path / "dark.jpg", tmp_path / "bright.jpg"
    Image.new("RGB", (1280, 720), (10, 15, 40)).save(dark)
    Image.new("RGB", (1280, 720), (250, 250, 250)).save(bright)
    ok = tp.mobile_check(dark, "TOO SMALL")
    assert ok["ok"] and ok["text_px_at_mobile"] >= tp.MIN_MOBILE_TEXT_PX
    assert not tp.mobile_check(bright, "TOO SMALL")["ok"]
    assert tp.mobile_check(dark, "")["ok"]                          # no text: the image carries it


def test_each_concept_can_have_its_own_background_and_no_text(env, tmp_path):
    from PIL import Image
    from ytauto.stages import metadata
    d = tmp_path / "v"
    d.mkdir()
    Image.new("RGB", (1280, 720), (0, 0, 80)).save(d / "default.jpg")
    Image.new("RGB", (1280, 720), (200, 0, 0)).save(d / "thumb_concept_2.jpg")
    concept = {"index": 1}
    assert tp.background_for(d, concept, d / "default.jpg").name == "thumb_concept_2.jpg"
    assert tp.background_for(d, {"index": 0}, d / "default.jpg").name == "default.jpg"
    names = metadata.thumbnails(["", "HIDDEN"], d / "default.jpg", d, 1.0, [d / "default.jpg", d / "thumb_concept_2.jpg"], [1.0, 1.0])
    first = Image.open(d / names[0]).convert("RGB").getpixel((300, 300))
    second = Image.open(d / names[1]).convert("RGB").getpixel((1200, 650))
    assert first[2] > 60 and first[0] < 20 and second[0] > 150               # plain first, red concept background second


def test_thumbnail_settings_are_validated():
    n = niche_mod.normalize(copy.deepcopy(_niche_raw()))
    n["packaging"]["thumbnail"]["scoring"]["curiosity"]["weight"] = 50
    assert any("thumbnail.scoring" in p for p in niche_mod.problems(n))


def test_uploaded_thumbnail_approach_reaches_analytics():
    from ytauto.stages.analytics import _thumb_approach
    meta = {"thumbnail_concepts": [{"approach": "scale"}, {"approach": "mystery"}], "chosen_thumbnail": 1}
    assert _thumb_approach(meta) == "mystery" and _thumb_approach({}) is None



# ---------------------------------------------------------------- titles (stages/title_plan.py)

from ytauto.stages import title_plan as ti


def _tplan(cfg):
    return ti._fake(cfg, _good(cfg))


def test_title_score_weights_and_bands(env):
    cfg, _, _ = env
    c = _tplan(cfg).candidates[0]
    for x in c.scores:
        x.score = 10
    assert ti.weighted(cfg, c) == 100 and ti.band(cfg, 100) == "exceptional"
    for x in c.scores:
        x.score = 10 if x.criterion == "curiosity" else 4
    assert ti.weighted(cfg, c) == 55.0 and ti.band(cfg, 55).startswith("weak")


@pytest.mark.parametrize("title, problem", [
    ("How Does the Internet Travel Across the Ocean? A Very Long Look Inside", "characters"),
    ("The SHOCKING TRUTH About GPS", "capitals"),
    ("Why Space Is Silent!!", "exclamation"),
    ("Scientists Are Shocked by This Ocean", "banned phrase"),
    ("The 2024 Discovery Under the Ice", "date"),
    ("You Should Invest in Quantum Stocks", "red line"),
    ("Spark & Proof Explains Black Holes", "channel name"),
])
def test_bad_titles_are_rejected(env, title, problem):
    cfg, _, _ = env
    assert any(problem in p for p in ti.title_problems(cfg, title, "")), ti.title_problems(cfg, title, "")


def test_good_titles_and_acronyms_pass(env):
    cfg, _, _ = env
    for t in ("How GPS Knows Exactly Where You Are", "Why AI Can't Read Its Own Proofs", "What NASA Found Under Europa's Ice"):
        assert ti.title_problems(cfg, t, "") == [], t
    assert ti.title_problems(cfg, "The 2019 Alligator Experiment", "In 2019, scientists sank three alligators") == []


def test_title_plans_need_twenty_in_the_mix_without_copies(env):
    cfg, _, _ = env
    assert ti.plan_problems(cfg, _tplan(cfg)) == []
    short = _tplan(cfg)
    short.candidates = short.candidates[:12]
    assert any("need 20" in x for x in ti.plan_problems(cfg, short))
    samey = _tplan(cfg)
    for c in samey.candidates:
        c.strategy, c.title = "curiosity", "Why the Ocean Is Deeper Than You Think"
    out = ti.plan_problems(cfg, samey)
    assert any("mystery titles" in x for x in out) and any("near-duplicate" in x for x in out)


def test_selection_rejects_misleading_and_copied_titles_and_picks_distinct_ab(env):
    cfg, _, _ = env
    plan = _tplan(cfg)
    plan.candidates[0].misleading, plan.candidates[0].accuracy_note = True, "the video never shows this"
    for x in plan.candidates[0].scores:
        x.score = 10                                              # a perfect score never overrides accuracy
    comp = {"phrases": {"x": {"results": [{"title": plan.candidates[1].title + "?", "views": 10}]}}}
    r = ti.select(cfg, plan, _good(cfg), comp)
    rows = {c["index"]: c for c in r["candidates"]}
    assert not rows[0]["eligible"] and "misleading" in rows[0]["problems"][0]
    assert not rows[1]["eligible"] and "existing video" in " ".join(rows[1]["problems"])
    ab = ti.ab_titles(r)
    assert len(ab) == 3 and len({c["strategy"] for c in ab}) == 3 and r["recommended"] == r["top5"][0]
    assert len(ti.top_titles(r)) == 5 and "not ctr" in r["note"].lower()


def test_title_plan_is_cached_reported_and_errors_shown(env, tmp_path):
    cfg, _, llm = env
    d = tmp_path / "v"
    r = ti.ensure(cfg, llm, _good(cfg), d)
    report = (d / "title_plan.md").read_text(encoding="utf-8")
    for must in ("Video analysis", "Candidates", "Top five", "Recommendation", "A/B tests", "SEO", "Search volume: not available"):
        assert must in report, must
    assert r["competition"]["available"] is False                # dry run: no YouTube calls, and it says so
    calls = []

    class Count:
        def parse(self, **k):
            calls.append(1)
            return k["fake"]()
    ti.ensure(cfg, Count(), _good(cfg), d)
    assert calls == []
    bad = ti.ensure(cfg, StubLLM(fail={"TitlePlan"}), _good(cfg), tmp_path / "w")
    assert bad["status"] == "error" and ti.top_titles(bad) == []


def test_competition_uses_real_search_results(env, monkeypatch):
    from ytauto.stages import ideas as ideas_mod
    cfg, _, _ = env
    live = dataclasses.replace(cfg, dry_run=False)
    monkeypatch.setenv("YOUTUBE_API_KEY", "test-key")

    def fake_get(path, **params):
        if path == "search":
            return {"items": [{"id": {"videoId": "a"}}, {"id": {"videoId": "b"}}]}
        return {"items": [{"snippet": {"title": "How GPS Works", "channelTitle": "C"}, "statistics": {"viewCount": "1000"}},
                          {"snippet": {"title": "GPS Explained", "channelTitle": "D"}, "statistics": {"viewCount": "3000"}}]}
    monkeypatch.setattr(ideas_mod, "_get", fake_get)
    comp = ti.competition(live, ["how gps works"])
    assert comp["available"] and comp["phrases"]["how gps works"]["median_views"] == 2000
    assert "volume is not available" in comp["note"].lower()


def test_measured_title_results_are_labelled_and_strategy_recorded(env):
    from ytauto.stages.analytics import _title_strategy
    cfg, db, _ = env
    v = {"title": "T", "metadata": {"titles": ["A", "B"], "chosen_title": 1, "title_strategies": {"B": "mystery"}}}
    assert _title_strategy(v) == "mystery"
    assert ti.measured_titles(cfg, db) == ""                    # nothing published: nothing claimed


def test_title_settings_are_validated():
    n = niche_mod.normalize(copy.deepcopy(_niche_raw()))
    n["packaging"]["title"]["scoring"]["curiosity"]["weight"] = 40
    n["packaging"]["title"]["max_chars"] = 150
    out = niche_mod.problems(n)
    assert any("title.scoring" in p for p in out) and any("max_chars" in p for p in out)



def test_a_chosen_title_survives_writing_and_rewrites(env):
    from ytauto.stages import script as st
    cfg, db, llm = env
    vid = db.create_video(Status.BRIEF_APPROVED, pillar="how_it_works", title="t", premise="p",
                          idea={"chosen_title": "How GPS Knows Where You Are"}, outlier_ratio=5)
    _save_brief(cfg, vid)
    cfg.settings["scoring"]["script_threshold"] = 95             # force rewrites
    scorer.write_and_improve(cfg, db, llm, db.get(vid))
    assert db.get(vid)["script"]["title"] == "How GPS Knows Where You Are"
    assert st.lock_title({"idea": {}}, _good(cfg)).title == _good(cfg).title   # nothing locked: unchanged



def test_brief_fills_in_urls_the_research_lists():
    from ytauto.schemas import Brief, Claim
    from ytauto.stages import brief
    research = ("## Sources\n- Quanta Magazine, column, 9 Oct: https://www.quantamagazine.org/x\n"
                "- Retraction Watch, 8 Oct 2026: https://retractionwatch.com/y\n")
    b = Brief(claims=[Claim(id=1, text="t", source="Quanta Magazine (9 Oct)", status="supported"),
                      Claim(id=2, text="t", source="Nature, a paper", status="supported"),
                      Claim(id=3, text="t", source="Retraction Watch, https://retractionwatch.com/y", status="supported")],
              concepts=[], chosen_concept=0, hooks=[], chosen_hook=0, outline=[], recommendation="")
    out = brief.attach_urls(b, research)
    assert out.claims[0].source.endswith("https://www.quantamagazine.org/x")
    assert out.claims[1].source == "Nature, a paper"                      # not in the research: nothing invented
    assert out.claims[2].source.count("https://") == 1



def test_improve_continues_from_the_current_draft(env, monkeypatch):
    from ytauto.stages import script as st
    cfg, db, llm = env
    vid = db.create_video(Status.NEEDS_HUMAN, pillar="how_it_works", title="t", premise="p", idea={}, outlier_ratio=5)
    _save_brief(cfg, vid)
    monkeypatch.setattr(st, "write", lambda *a, **k: pytest.fail("improve must not write a new script"))
    draft = st._fake_script({"title": "Existing draft"})
    scorer.write_and_improve(cfg, db, llm, db.get(vid), start=draft, patience=2, attempts=2)
    v = db.get(vid)
    assert v["script"]["title"] == "Existing draft" and v["status"] in (Status.SCRIPT_READY, Status.SCRIPT_NEEDS_REVIEW)
    assert "current draft" in (cfg.video_dir(vid) / "script_review.md").read_text(encoding="utf-8")


def test_flow_clips_are_reviewed_against_their_own_prompt(tmp_path):
    from ytauto.stages import assets
    (tmp_path / "ai_clips").mkdir()
    (tmp_path / "ai_clips" / "prompts.json").write_text('{"line_007": "an hourglass beside a laptop"}', encoding="utf-8")
    assert assets.ai_prompt(tmp_path, 7) == "an hourglass beside a laptop"
    assert assets.ai_prompt(tmp_path, 8) == "" and assets.ai_prompt(tmp_path, None) == ""
    (tmp_path / "ai_clips" / "prompts.json").write_text("not json", encoding="utf-8")
    assert assets.ai_prompt(tmp_path, 7) == ""


def test_thumbnail_text_always_fits_something():
    from ytauto.stages import metadata
    for text in ("AI", "722 PAPERS", "ONE SYMBOL", "OPENAI'S 722 MATHS PAPERS: HOW MANY ARE PROOFS",
                 "SUPERCALIFRAGILISTICEXPIALIDOCIOUS", "HOW MANY ARE PROOFS?"):
        wrapped, f = metadata._fit_thumb_text(text)
        assert wrapped.replace("\n", " ") == text and f.size >= 60
    wrapped, _ = metadata._fit_thumb_text("57 BAR OF PRESSURE")
    assert "57\n" not in wrapped                                  # strict rules still win when they can


def test_footage_that_passed_review_stays_passed(tmp_path):
    from ytauto.stages import review
    shots = [{"line": 1, "source_key": "px:1"}, {"line": 2, "source_key": "px:2"}, {"line": 3, "source_key": ""}]
    assert review.settle(tmp_path, shots, []) == []                       # first run: both stock shots pass
    flip = [{"shot": 0, "problem": "off_topic", "detail": "now judged off-topic"},
            {"shot": 1, "problem": "text", "detail": "burned-in text"}]
    kept = review.settle(tmp_path, shots, flip)
    assert [i["shot"] for i in kept] == [1]                               # the flip is ignored; a text fault is not
    assert review.settle(tmp_path, shots, [{"shot": 0, "problem": "people", "detail": "a face, this time"}]) == []
    other_line = [{"line": 9, "source_key": "px:1"}]                      # the same clip on another line is judged afresh
    assert review.settle(tmp_path, other_line, [{"shot": 0, "problem": "off_topic", "detail": "x"}])


def test_parallel_map_keeps_order_and_runs_at_once(env):
    import threading, time
    from ytauto.llm import parallel_map
    import dataclasses
    cfg = dataclasses.replace(env[0], dry_run=False)
    cfg.settings["llm"]["parallel"] = 3
    live, peak, lock = 0, 0, threading.Lock()

    def work(n):
        nonlocal live, peak
        with lock:
            live += 1
            peak = max(peak, live)
        time.sleep(0.15)
        with lock:
            live -= 1
        return n * 2
    assert parallel_map(cfg, work, range(6)) == [0, 2, 4, 6, 8, 10]       # results stay in order
    assert peak >= 2                                                      # and the calls overlapped
    cfg.settings["llm"]["parallel"] = 1
    peak = 0
    parallel_map(cfg, work, range(3))
    assert peak == 1                                                      # 1 = one at a time


def test_unchanged_clean_tiles_are_not_reviewed_again(env, tmp_path):
    from PIL import Image
    from ytauto.schemas import FrameReview
    from ytauto.stages import review
    import dataclasses
    cfg = dataclasses.replace(env[0], dry_run=False)
    d = tmp_path / "v"
    d.mkdir()
    shots = [{"line": 0, "visual": "a", "label": ""}, {"line": 0, "visual": "b", "label": ""}]
    for i, colour in enumerate(("red", "blue")):
        Image.new("RGB", (64, 36), colour).save(d / f"shot_{i:03d}.jpg")
    seen_calls = []

    class Fake:
        def parse(self, *, prompt, images, **_):
            seen_calls.append(prompt)
            return FrameReview(issues=[])

    class Narr:
        narration = "n"

    class S:
        def lines(self):
            return [Narr()]
    review.footage(cfg, Fake(), S(), shots, d)
    assert len(seen_calls) == 1 and "#0" in seen_calls[0] and "#1" in seen_calls[0]
    review.footage(cfg, Fake(), S(), shots, d)
    assert len(seen_calls) == 1                                           # nothing changed: nothing sent
    Image.new("RGB", (64, 36), "green").save(d / "shot_001.jpg")
    review.footage(cfg, Fake(), S(), shots, d)
    assert len(seen_calls) == 2 and "#1" in seen_calls[1] and "#0" not in seen_calls[1]   # only the changed shot


def test_freeze_pairs_survive_a_missing_end_and_the_intro_black_is_intended(env, monkeypatch):
    import subprocess
    from ytauto.stages import evidence
    cfg, _, _ = env
    err = ("freeze_start: 23.4\nfreeze_duration: 2.7\nfreeze_end: 26.1\n"
           "freeze_start: 59.8\n"                                       # its end never logged
           "freeze_start: 85.8\nfreeze_duration: 2.9\nfreeze_end: 88.7\n"
           "black_start:22.1 black_end:22.7 black_duration:0.6\n")
    monkeypatch.setattr(evidence, "_ff", lambda *a, **k: subprocess.CompletedProcess([], 0, "", err))
    scan = evidence.scan_video(__import__("pathlib").Path("x.mp4"), cfg)
    assert [(f["start"], round(f["duration"], 1)) for f in scan["freeze"]] == [(23.4, 2.7), (85.8, 2.9)]   # no invented 28 s freeze
    shots = [{"duration": 22.135}, {"duration": 4.0, "intro": True}, {"duration": 30.0}]
    out = evidence.classify_picture(scan, shots, 56.0, cfg)
    assert out["unexpected_black"] == []                                 # the channel intro sting starts dark on purpose
    scan["black"] = [{"start": 40.0, "end": 41.0, "duration": 1.0}]
    assert evidence.classify_picture(scan, shots, 56.0, cfg)["unexpected_black"]   # black elsewhere is still a defect

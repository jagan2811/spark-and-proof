"""Regression tests for the 2026-11-13 project audit (docs/project-audit/). Each test names the issue it covers.
Everything external is faked: no Claude, no YouTube, no Telegram, no ffmpeg runs."""
import dataclasses
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest

from tests.test_architecture import FakeAnalytics
from tests.test_pipeline import _good, env  # noqa: F401
from ytauto.db import Status
from ytauto.llm import LLMError


class _FlakyLLM:
    """Fails the first `fail` calls, then answers with the caller's fake (the dry-run answer)."""

    def __init__(self, fail=1):
        self.fail, self.calls = fail, 0

    def parse(self, *, fake, **_):
        self.calls += 1
        if self.calls <= self.fail:
            raise LLMError("Could not reach the Claude API")
        return fake()


# ---------------------------------------------------------------- AUD-04: plan failures were cached as final

def test_a_failed_title_plan_is_retried_not_served_from_cache(env, tmp_path):
    from ytauto.stages import title_plan
    cfg, _, _ = env
    cfg.settings["scoring"]["judge_retries"] = 0
    script, llm = _good(cfg), _FlakyLLM(fail=1)
    first = title_plan.ensure(cfg, llm, script, tmp_path)
    assert first["status"] == "error"
    second = title_plan.ensure(cfg, llm, script, tmp_path)          # the outage is over
    assert second.get("status") != "error" and second["candidates"] and llm.calls == 2


def test_a_failed_thumbnail_plan_is_retried_not_served_from_cache(env, tmp_path):
    from ytauto.stages import thumbnail_plan
    cfg, _, _ = env
    cfg.settings["scoring"]["judge_retries"] = 0
    script, llm = _good(cfg), _FlakyLLM(fail=1)
    titles = ["One title", "Two title"]
    assert thumbnail_plan.ensure(cfg, llm, script, titles, tmp_path)["status"] == "error"
    second = thumbnail_plan.ensure(cfg, llm, script, titles, tmp_path)
    assert second.get("status") != "error" and second["concepts"] and llm.calls == 2


def test_a_good_title_plan_is_still_cached(env, tmp_path):
    from ytauto.stages import title_plan
    cfg, _, _ = env
    script, llm = _good(cfg), _FlakyLLM(fail=0)
    title_plan.ensure(cfg, llm, script, tmp_path)
    title_plan.ensure(cfg, llm, script, tmp_path)
    assert llm.calls == 1                                              # unchanged script: no second call


# ---------------------------------------------------------------- AUD-02: late snapshots stored with later data

def test_late_snapshots_are_measured_at_their_own_age(env, monkeypatch):
    from ytauto import youtube_auth
    from ytauto.stages import analytics
    cfg, db, _ = env
    live = dataclasses.replace(cfg, dry_run=False)
    published = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=10)
    publish_at = published.strftime("%Y-%m-%dT%H:%M:%SZ")
    vid = db.create_video(Status.SCHEDULED, pillar="p", title="t", premise="p", idea={})
    db.update(vid, youtube_id="yt1", publish_at=publish_at, metadata={})
    ends, live_lists = [], []

    class Recording(FakeAnalytics):
        def reports(self):
            inner = super().reports()

            class Q:
                def query(self, **k):
                    if k["metrics"] == analytics.METRICS:
                        ends.append(k["endDate"])
                    return inner.query(**k)
            return Q()

    class YT:
        def videos(self):
            class V:
                def list(self, part, **k):
                    live_lists.append(part)
                    return type("R", (), {"execute": lambda s: {"items": [
                        {"status": {"privacyStatus": "public"}, "snippet": {"publishedAt": publish_at},
                         "statistics": {"viewCount": "999"}}]}})()
            return V()
    monkeypatch.setattr(youtube_auth, "youtube", lambda: YT())
    monkeypatch.setattr(youtube_auth, "analytics", lambda: Recording({}))
    assert analytics.collect(live, db) == 4                            # 6h, 24h, 48h and 7d were all overdue
    want = [(published + timedelta(hours=h)).date().isoformat() for h in (6, 24, 48, 168)]
    assert ends == want                                                # each window ends at its own age, not today
    snaps = db.metrics(vid)
    assert all(snaps[n]["collected_late"] for n in ("6h", "24h", "48h", "7d"))
    assert snaps["6h"].get("views") is None                            # today's live count (999) is not passed off as the 6h count
    assert live_lists == ["status,snippet"]                            # only the publish-time check; no live statistics


def test_an_on_time_snapshot_still_uses_live_counts(env, monkeypatch):
    from ytauto import youtube_auth
    from ytauto.stages import analytics
    cfg, db, _ = env
    live = dataclasses.replace(cfg, dry_run=False)
    published = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=7)
    publish_at = published.strftime("%Y-%m-%dT%H:%M:%SZ")
    vid = db.create_video(Status.SCHEDULED, pillar="p", title="t", premise="p", idea={})
    db.update(vid, youtube_id="yt1", publish_at=publish_at, metadata={})

    class YT:
        def videos(self):
            return type("V", (), {"list": lambda s, **k: type("R", (), {"execute": lambda s: {"items": [
                {"status": {"privacyStatus": "public"}, "snippet": {"publishedAt": publish_at},
                 "statistics": {"viewCount": "12"}}]}})()})()
    monkeypatch.setattr(youtube_auth, "youtube", lambda: YT())
    monkeypatch.setattr(youtube_auth, "analytics", lambda: FakeAnalytics({}))
    assert analytics.collect(live, db) == 1
    snap = db.metrics(vid)["6h"]
    assert snap["views"] == 12 and not snap["collected_late"]


# ---------------------------------------------------------------- AUD-05: report crashed on unready analytics

def test_report_skips_snapshots_without_watch_data(env):
    from ytauto.stages import analytics
    cfg, db, _ = env
    for k, (views, avp) in enumerate(((40, None), (100, 31.0), (80, 25.0), (60, 20.0))):
        vid = db.create_video(Status.SCHEDULED, pillar="how_it_works", title=f"t{views}", premise="p", idea={})
        db.update(vid, score_card={"scores": [{"criterion": "hook", "score": 6 + k}]})
        db.save_metrics(vid, "7d", {"views": views, "averageViewPercentage": avp})
    text = analytics.report(cfg, db, "7d")                             # used to raise TypeError on None
    assert "4 videos with 7d data" in text
    assert "hook: +" in text or "hook: -" in text                      # the three videos with data still correlate


# ---------------------------------------------------------------- AUD-06: Studio CTR never reached the writer

def test_studio_ctr_reaches_the_writer_and_the_title_planner(env):
    from ytauto.stages import analytics, title_plan
    cfg, db, _ = env
    vid = db.create_video(Status.SCHEDULED, pillar="p", title="Title one", premise="p", idea={})
    db.update(vid, youtube_id="yt1", publish_at="2026-11-01T15:00:00Z",
              metadata={"titles": ["Title one"], "chosen_title": 0, "title_strategies": {"Title one": "curiosity"},
                        "studio": {"impressions": 1500, "ctr": 2.7, "recorded_at": "x"}})
    db.save_metrics(vid, "7d", {"views": 152, "averageViewPercentage": 26.0, "analytics_ready": True})
    assert "CTR 2.7% on 1,500 impressions" in analytics.lessons_for_writer(cfg, db)
    assert "CTR 2.7%" in title_plan.measured_titles(cfg, db)


# ---------------------------------------------------------------- AUD-03: a Telegram failure stopped the whole run

def test_a_messaging_failure_does_not_stop_the_run(env, monkeypatch):
    import requests
    from ytauto import approvals, pipeline
    cfg, db, llm = env
    vid = db.create_video(Status.IDEA_APPROVED, pillar="how_it_works", title="t", premise="p", idea={})

    def down(*a, **k):
        raise requests.ConnectionError("api.telegram.org unreachable")
    monkeypatch.setattr(approvals, "poll", down)
    monkeypatch.setattr(approvals, "notify", down)
    said = []
    pipeline.run_once(cfg, db, llm, log=said.append)
    assert db.get(vid)["status"] == Status.BRIEF_READY                # the brief was still written
    assert any("Telegram" in s for s in said)                          # and the failure was reported, not hidden
    assert not any("brief error" in (e["note"] or "") for e in db.events(vid))   # a notice failure is not a stage failure


def test_a_failed_update_does_not_stop_later_updates_or_replay_them(env, monkeypatch, tmp_path):
    from ytauto import approvals
    cfg, db, _ = env
    a = db.create_video(Status.IDEA_PROPOSED, pillar="p", title="a", premise="p", idea={})
    b = db.create_video(Status.IDEA_PROPOSED, pillar="p", title="b", premise="p", idea={})
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    updates = [{"update_id": 7, "callback_query": {"id": "q1", "data": f"a:{a}", "message": {"chat": {"id": 42}}}},
               {"update_id": 8, "callback_query": {"id": "q2", "data": f"a:{b}", "message": {"chat": {"id": 42}}}}]

    def telegram(method, **payload):
        if method == "getUpdates":
            return {"result": [u for u in updates if u["update_id"] >= payload["offset"]]}
        if method == "answerCallbackQuery" and payload["callback_query_id"] == "q1":
            raise OSError("answer failed")
        return {}
    monkeypatch.setattr(approvals, "_telegram", telegram)
    assert approvals.poll(db) == 2                                     # the second press is still applied
    assert db.get(a)["status"] == db.get(b)["status"] == Status.IDEA_APPROVED
    assert approvals.offset_file(db).read_text() == "9"                # both consumed: nothing replays
    assert approvals.offset_file(db).parent == cfg.db_path.parent      # AUD-31: beside this database, not the real db/


# ---------------------------------------------------------------- AUD-07: ffmpeg had no timeout

def test_a_hung_ffmpeg_becomes_a_clear_error(monkeypatch):
    from ytauto import media_tools

    def hang(args, **k):
        assert k.get("timeout"), "ffmpeg must run with a timeout"
        raise subprocess.TimeoutExpired(args, k["timeout"])
    monkeypatch.setattr(media_tools.subprocess, "run", hang)
    with pytest.raises(RuntimeError, match="did not finish within"):
        media_tools.ffmpeg("-i", "x.mp4", "y.mp4")


def test_a_remade_clip_is_never_judged_on_the_old_clips_frames(tmp_path, monkeypatch):
    from PIL import Image
    from ytauto.stages import visual_plan
    out = tmp_path / "line_005.jpg"
    for k in range(6):                                                 # frames left by the rejected first clip
        Image.new("RGB", (48, 27), (255, 0, 0)).save(tmp_path / f"line_005_{k}.jpg")

    def ffmpeg_fails(args, **k):
        if args[0] == "ffprobe":
            return subprocess.CompletedProcess(args, 0, "8.0\n", "")
        return subprocess.CompletedProcess(args, 1, b"", b"corrupt")   # the new clip can't be decoded: writes nothing
    monkeypatch.setattr(visual_plan.subprocess, "run", ffmpeg_fails)
    assert visual_plan.frames(tmp_path / "line_005.mp4", out, 6) is None   # a failure, not the old red frames


def test_the_env_template_holds_no_values(tmp_path):
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    filled = [line.split("=", 1)[0] for line in (root / ".env.example").read_text(encoding="utf-8").splitlines()
              if "=" in line and not line.lstrip().startswith("#") and line.split("=", 1)[1].strip()]
    assert filled == ["DRY_RUN"]                                       # secrets belong in .env, never in the template


# ---------------------------------------------------------------- AUD-08: a video row without its "created" event

def test_a_new_video_and_its_created_event_are_one_transaction(env, monkeypatch):
    cfg, db, _ = env
    real = db._event

    def broken(*a, **k):
        raise RuntimeError("disk full")
    monkeypatch.setattr(db, "_event", broken)
    with pytest.raises(RuntimeError):
        db.create_video(Status.IDEA_PROPOSED, pillar="p", title="t", premise="p", idea={})
    monkeypatch.setattr(db, "_event", real)
    assert db.all() == []                                              # no half-created row


# ---------------------------------------------------------------- AUD-09: unknown ids crashed the CLI

@pytest.mark.parametrize("cmd", [["retry", "999"], ["show", "999"], ["reject", "999"], ["performance", "999"],
                                 ["improve", "999"], ["title", "999", "A title"]])
def test_unknown_video_ids_give_a_message_not_a_traceback(env, monkeypatch, capsys, cmd):
    from ytauto import __main__ as cli
    monkeypatch.setattr(sys, "argv", ["ytauto", *cmd])
    with pytest.raises(SystemExit) as e:
        cli.main()
    assert "999" in str(e.value)


# ================================================================ phase 1 of docs/project-audit/ACTION_PLAN.md

# ---------------------------------------------------------------- AUD-13: writing commands wait for a running `run`

def test_a_writing_command_refuses_while_a_run_holds_the_lock(env, monkeypatch):
    from ytauto import __main__ as cli, pipeline
    cfg, db, _ = env
    vid = db.create_video(Status.IDEA_PROPOSED, pillar="p", title="t", premise="p", idea={})
    monkeypatch.setattr(sys, "argv", ["ytauto", "approve", str(vid)])
    with pipeline.single_run(cfg.db_path.parent / "run.lock") as free:   # a run is working
        assert free
        with pytest.raises(SystemExit) as e:
            cli.main()
        assert "run.lock" in str(e.value)
    assert db.get(vid)["status"] == Status.IDEA_PROPOSED              # nothing was changed
    cli.main()                                                         # the run finished: now it goes through
    assert db.get(vid)["status"] == Status.IDEA_APPROVED
    with pipeline.single_run(cfg.db_path.parent / "run.lock") as free:
        assert free                                                    # and the command released the lock


def test_read_only_commands_never_wait_for_the_lock(env, monkeypatch, capsys):
    from ytauto import __main__ as cli, pipeline
    cfg, db, _ = env
    db.create_video(Status.IDEA_PROPOSED, pillar="p", title="visible", premise="p", idea={})
    monkeypatch.setattr(sys, "argv", ["ytauto", "status"])
    with pipeline.single_run(cfg.db_path.parent / "run.lock"):
        cli.main()
    assert "visible" in capsys.readouterr().out


# ---------------------------------------------------------------- AUD-29: the parallax render can't hang

class _Ffmpeg:
    """A Popen stand-in: `hang` never reads its input and never exits until killed."""

    def __init__(self, hang):
        import threading
        self.killed, self.hang = threading.Event(), hang
        outer = self

        class In:
            def write(self, b):
                if outer.hang:
                    outer.killed.wait(10)
                    raise BrokenPipeError

            def close(self):
                pass

        class Err:
            def read(self):
                if outer.hang:
                    outer.killed.wait(10)
                return b""
        self.stdin, self.stderr = In(), Err()

    def kill(self):
        self.killed.set()

    def wait(self):
        if self.hang:
            self.killed.wait(10)
            return -9
        return 0


@pytest.mark.parametrize("hang", [True, False])
def test_a_stuck_parallax_render_is_stopped(env, monkeypatch, tmp_path, hang):
    import numpy as np
    from PIL import Image
    from ytauto import media_tools
    from ytauto.stages import render
    cfg, _, _ = env
    Image.new("RGB", (64, 36)).save(tmp_path / "still.jpg")
    monkeypatch.setattr(media_tools, "TIMEOUT_S", 0.3)
    monkeypatch.setattr(render.parallax, "cached_depth", lambda *a: None)
    monkeypatch.setattr(render.parallax, "frames", lambda *a: (np.zeros((2, 2, 3), np.uint8) for _ in range(3)))
    monkeypatch.setattr(render.subprocess, "Popen", lambda *a, **k: _Ffmpeg(hang))
    if hang:
        with pytest.raises(RuntimeError, match="did not finish"):
            render._parallax_clip(cfg, "still.jpg", 0.1, "clip.mp4", (1.0, 1.1), None, cwd=tmp_path)
    else:
        render._parallax_clip(cfg, "still.jpg", 0.1, "clip.mp4", (1.0, 1.1), None, cwd=tmp_path)   # unchanged


# ---------------------------------------------------------------- AUD-24: a failed Short upload is tried again

def _scheduled_with_short(db, publish_in: timedelta):
    vid = db.create_video(Status.SCHEDULED, pillar="p", title="t", premise="p", idea={})
    when = (datetime.now(timezone.utc) + publish_in).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.update(vid, youtube_id="yt1", publish_at=when,
              metadata={"short": {"file": "short.mp4", "title": "s", "hashtags": []}})
    return vid


def test_a_failed_short_is_uploaded_on_a_later_run_exactly_once(env, monkeypatch):
    from ytauto import pipeline
    cfg, db, llm = env
    vid = _scheduled_with_short(db, timedelta(days=2))
    calls = []

    def upload_short(cfg_, short, d, full_id, publish_at, video):
        calls.append(full_id)
        if len(calls) == 1:
            raise RuntimeError("HttpError 503")
        return "short1"
    monkeypatch.setattr(pipeline.upload, "upload_short", upload_short)
    pipeline.run_once(cfg, db, llm, log=lambda s: None)
    assert db.get(vid)["metadata"]["short"].get("youtube_id") is None and db.error_streak(vid, "short") == 1
    pipeline.run_once(cfg, db, llm, log=lambda s: None)
    assert db.get(vid)["metadata"]["short"]["youtube_id"] == "short1"
    pipeline.run_once(cfg, db, llm, log=lambda s: None)
    assert calls == ["yt1", "yt1"]                                     # never uploaded twice


def test_a_short_too_late_for_its_video_is_left_to_you_once(env, monkeypatch):
    from ytauto import pipeline
    cfg, db, llm = env
    cfg.settings["upload"]["short_delay_days"] = 0   # the Short goes out with its video (a delayed one: test_architecture)
    vid = _scheduled_with_short(db, timedelta(minutes=10))
    monkeypatch.setattr(pipeline.upload, "upload_short", lambda *a: pytest.fail("can't be scheduled into the past"))
    pipeline.run_once(cfg, db, llm, log=lambda s: None)
    pipeline.run_once(cfg, db, llm, log=lambda s: None)
    notes = [e["note"] for e in db.events(vid) if "Short was not uploaded" in (e["note"] or "")]
    assert len(notes) == 1 and "short.mp4" in notes[0]


# ---------------------------------------------------------------- AUD-30: tests never write the real lessons log

def test_lessons_go_to_the_configured_log_not_the_real_one(env, tmp_path):
    import hashlib
    from pathlib import Path
    from ytauto.schemas import Lessons
    from ytauto.stages import analytics
    cfg, db, _ = env
    real = Path(__file__).resolve().parents[1] / "docs" / "LESSONS.md"
    before = hashlib.sha1(real.read_bytes()).hexdigest()
    vid = db.create_video(Status.SCHEDULED, pillar="p", title="t", premise="p", idea={})
    db.update(vid, youtube_id="yt1", publish_at="2026-11-01T15:00:00Z", metadata={})
    db.save_metrics(vid, "7d", {"views": 120, "averageViewPercentage": 30.0})

    class Writer:
        def parse(self, **k):
            return Lessons(lessons=["a lesson from a test"])
    analytics.review(cfg, db, db.get(vid), Writer())
    assert "a lesson from a test" in analytics.lessons_file().read_text(encoding="utf-8")
    assert analytics.lessons_file() == tmp_path / "LESSONS.md"
    assert hashlib.sha1(real.read_bytes()).hexdigest() == before


# ================================================================ phase 3 of docs/project-audit/ACTION_PLAN.md

# ---------------------------------------------------------------- AUD-21: research fetches only public web pages

class _Page:
    def __init__(self, status=200, text="", location=None):
        self.status_code, self.text = status, text
        self.headers = {"Content-Type": "text/html", **({"Location": location} if location else {})}


@pytest.mark.parametrize("url", ["http://127.0.0.1/admin", "http://localhost.internal/", "http://10.0.0.5/x",
                                 "http://169.254.169.254/latest/meta-data", "http://[::1]:8080/", "http://100.64.0.1/",
                                 "file:///C:/Windows/win.ini", "ftp://example.org/x"])
def test_research_never_fetches_local_or_non_web_addresses(env, monkeypatch, url):
    from ytauto.stages import research
    monkeypatch.setattr(research, "_addresses", lambda host: ["192.168.1.20"])   # a name pointing into the LAN
    monkeypatch.setattr(research.requests, "get", lambda *a, **k: pytest.fail(f"fetched {a[0]}"))
    text, why = research.page_text(url)
    assert text is None and why.startswith("not checkable")


def test_a_redirect_is_checked_before_it_is_followed(env, monkeypatch):
    from ytauto.stages import research
    calls = []

    def get(url, **k):
        calls.append(url)
        assert k["allow_redirects"] is False
        return {"https://news.example.org/a": _Page(302, location="http://127.0.0.1/secret"),
                "https://news.example.org/b": _Page(301, location="/c"),
                "https://news.example.org/c": _Page(200, "<p>The real article text.</p>")}[url]
    monkeypatch.setattr(research.requests, "get", get)
    text, why = research.page_text("https://news.example.org/a")
    assert text is None and "127.0.0.1" in why and calls == ["https://news.example.org/a"]   # never requested
    text, why = research.page_text("https://news.example.org/b")
    assert "real article" in text and calls[-1] == "https://news.example.org/c"             # public hops still followed


def test_endless_redirects_stop(env, monkeypatch):
    from ytauto.stages import research
    monkeypatch.setattr(research.requests, "get", lambda url, **k: _Page(302, location=url + "x"))
    assert research.page_text("https://news.example.org/") == (None, f"unreachable (more than {research.MAX_REDIRECTS} redirects)")


# ---------------------------------------------------------------- AUD-22: the system prompt never goes on the command line

def test_a_long_system_prompt_goes_through_a_file(env, monkeypatch):
    import json
    from pathlib import Path
    from ytauto import llm as llm_mod
    from ytauto.schemas import VideoMetadata
    cfg, _, _ = env
    system = "Channel rules. " * 3000                                  # 45,000 characters, past Windows' 32,767 limit
    seen = {}

    def run(args, **kw):
        path = Path(args[args.index("--system-prompt-file") + 1])
        seen.update(args=args, cwd=kw["cwd"], text=path.read_text(encoding="utf-8"), path=path)
        out = {"is_error": False, "structured_output": {"titles": ["T"], "description": "D", "tags": [], "thumbnail_texts": []}}
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps(out), stderr="")
    monkeypatch.setattr(llm_mod.subprocess, "run", run)
    client = llm_mod.LLM.__new__(llm_mod.LLM)
    client.cfg, client.model, client.provider, client.client, client.cli = cfg, "m", "claude_code", None, "claude.exe"
    client._parse_cli(system, "the prompt", VideoMetadata, "medium")
    assert seen["text"] == system and "--system-prompt" not in seen["args"]
    assert sum(len(a) + 1 for a in seen["args"]) < 32767                 # the whole command line fits
    assert seen["path"].parent != Path(seen["cwd"])                    # the model's working folder stays empty
    assert not seen["path"].exists()                                   # removed after the call


# ---------------------------------------------------------------- AUD-25: a used-up YouTube quota waits, never fails

QUOTA_BODY = b'{"error": {"code": 403, "errors": [{"reason": "quotaExceeded", "domain": "youtube.quota"}]}}'


def _yt_response(status, body):
    import requests
    r = requests.Response()
    r.status_code, r._content, r.url = status, body, "https://www.googleapis.com/youtube/v3/search"
    return r


def test_a_used_up_quota_is_recorded_and_not_spent_again(env, monkeypatch):
    from ytauto import quota
    from ytauto.stages import ideas
    monkeypatch.setenv("YOUTUBE_API_KEY", "test-key")
    calls = []
    monkeypatch.setattr(ideas.requests, "get", lambda *a, **k: calls.append(1) or _yt_response(403, QUOTA_BODY))
    with pytest.raises(quota.QuotaExhausted):
        ideas._get("search", q="x")
    with pytest.raises(quota.QuotaExhausted):
        ideas._get("search", q="x")                                    # known: no second request
    assert len(calls) == 1 and quota.blocked_until() is not None
    assert quota.blocked_until(now=quota.blocked_until() + timedelta(seconds=1)) is None   # after the reset it's free


def test_another_403_is_an_ordinary_error(env, monkeypatch):
    import requests
    from ytauto import quota
    from ytauto.stages import ideas
    monkeypatch.setenv("YOUTUBE_API_KEY", "test-key")
    monkeypatch.setattr(ideas.requests, "get", lambda *a, **k: _yt_response(403, b'{"error": {"errors": [{"reason": "forbidden"}]}}'))
    with pytest.raises(requests.HTTPError):
        ideas._get("search", q="x")
    assert quota.blocked_until() is None


def test_an_upload_waits_for_the_quota_without_counting_a_failure(env, monkeypatch):
    import httplib2
    from googleapiclient.errors import HttpError
    from ytauto import pipeline
    cfg, db, llm = env
    vid = db.create_video(Status.FINAL_APPROVED, pillar="p", title="t", premise="p", idea={})
    calls = []

    def publish(*a):
        calls.append(1)
        raise HttpError(httplib2.Response({"status": 403}), QUOTA_BODY)
    monkeypatch.setattr(pipeline, "publish", publish)
    pipeline.run_once(cfg, db, llm, log=lambda s: None)
    assert db.get(vid)["status"] == Status.FINAL_APPROVED and db.error_streak(vid, "upload") == 0
    assert "upload waiting: YouTube API quota" in db.events(vid)[-1]["note"]
    events = len(db.events(vid))
    pipeline.run_once(cfg, db, llm, log=lambda s: None)
    assert calls == [1] and len(db.events(vid)) == events            # while used up: not tried, no new notes


def test_hashtags_wait_for_the_quota_and_are_not_cached_empty(env, monkeypatch, tmp_path):
    from ytauto import quota
    from ytauto.stages import shorts
    from tests.test_pipeline import _good
    cfg, _, _ = env
    monkeypatch.setenv("YOUTUBE_API_KEY", "test-key")
    quota.record()

    class NoCalls:
        def parse(self, **k):
            pytest.fail("no Claude call while the tags can't be measured")
    tags = shorts.hashtags(dataclasses.replace(cfg, dry_run=False), NoCalls(), _good(cfg), tmp_path)
    assert tags == {"long": [], "short": ["Shorts"]} and not (tmp_path / "hashtags.json").exists()


# ================================================================ phase 4 of docs/project-audit/ACTION_PLAN.md

# ---------------------------------------------------------------- AUD-26: PUBLISHED once YouTube shows it public

class _YouTube:
    """Data API stand-in: answers videos.list with `privacy`, and remembers which parts were asked for."""

    def __init__(self, privacy, published_at):
        self.privacy, self.published_at, self.parts = privacy, published_at, []

    def videos(self):
        outer = self

        class V:
            def list(self, part, **k):
                outer.parts.append(part)
                return type("R", (), {"execute": lambda s: {"items": [
                    {"status": {"privacyStatus": outer.privacy}, "snippet": {"publishedAt": outer.published_at},
                     "statistics": {"viewCount": "10"}}]}})()
        return V()


def _scheduled(db, hours_ago):
    when = (datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    vid = db.create_video(Status.SCHEDULED, pillar="how_it_works", title="t", premise="p", idea={})
    db.update(vid, youtube_id="yt1", publish_at=when, metadata={})
    return vid, when


def _live_services(monkeypatch, yt):
    from ytauto import youtube_auth
    monkeypatch.setattr(youtube_auth, "youtube", lambda: yt)
    monkeypatch.setattr(youtube_auth, "analytics", lambda: FakeAnalytics({}))


def test_a_video_public_on_schedule_becomes_published_and_is_measured(env, monkeypatch):
    from ytauto.stages import analytics
    cfg, db, _ = env
    live = dataclasses.replace(cfg, dry_run=False)
    vid, when = _scheduled(db, 30)
    yt = _YouTube("public", when)
    _live_services(monkeypatch, yt)
    assert analytics.collect(live, db) == 2                            # 6h and 24h
    v = db.get(vid)
    assert v["status"] == Status.PUBLISHED and v["publish_at"] == when
    assert not any("made public" in (e["note"] or "") for e in db.events(vid))   # on schedule: nothing to correct
    checks = yt.parts.count("status,snippet")
    analytics.collect(live, db)
    assert yt.parts.count("status,snippet") == checks                 # once public, never checked again


def test_a_video_still_private_after_its_time_is_not_measured(env, monkeypatch):
    from ytauto.stages import analytics
    cfg, db, _ = env
    live = dataclasses.replace(cfg, dry_run=False)
    vid, when = _scheduled(db, 30)
    _live_services(monkeypatch, _YouTube("private", when))
    assert analytics.collect(live, db) == 0
    assert db.get(vid)["status"] == Status.SCHEDULED and db.metrics(vid) == {}   # measured once it is really out


def test_a_used_up_quota_skips_the_publicity_check(env, monkeypatch):
    from ytauto import quota, youtube_auth
    from ytauto.stages import analytics
    cfg, db, _ = env
    live = dataclasses.replace(cfg, dry_run=False)
    scheduled, _ = _scheduled(db, 30)
    published, _ = _scheduled(db, 30)
    db.set_status(published, Status.PUBLISHED, "public")
    quota.record()
    monkeypatch.setattr(youtube_auth, "youtube", lambda: pytest.fail("the Data API must wait for its quota"))
    monkeypatch.setattr(youtube_auth, "analytics", lambda: FakeAnalytics({}))   # the Analytics API has its own quota
    assert analytics.collect(live, db) == 2                            # the public video is still measured
    assert db.get(scheduled)["status"] == Status.SCHEDULED and db.metrics(scheduled) == {}


def test_uploaded_videos_count_whether_public_yet_or_not(env):
    from ytauto import niche
    from ytauto.stages import analytics
    cfg, db, _ = env
    a, _ = _scheduled(db, 1)
    b, _ = _scheduled(db, 100)
    db.set_status(b, Status.PUBLISHED, "public")
    assert niche.distribution(cfg, db)["published"] == 2                # niche.yaml: uploaded videos count
    db.save_metrics(b, "7d", {"views": 50, "averageViewPercentage": 30.0, "analytics_ready": True})
    assert "1 videos with 7d data" in analytics.report(cfg, db, "7d")
    assert "50 views" in analytics.lessons_for_writer(cfg, db)


def test_diagnose_lists_published_videos(env, monkeypatch, capsys):
    from ytauto import __main__ as cli
    cfg, db, _ = env
    vid, _ = _scheduled(db, 100)
    db.update(vid, title="A public video")
    db.set_status(vid, Status.PUBLISHED, "public")
    monkeypatch.setattr(sys, "argv", ["ytauto", "diagnose"])
    cli.main()
    assert "A public video" in capsys.readouterr().out


def test_a_published_videos_pending_short_is_left_to_you_once(env, monkeypatch):
    from ytauto import pipeline
    cfg, db, llm = env
    cfg.settings["upload"]["short_delay_days"] = 0   # the Short goes out with its video (a delayed one: test_architecture)
    vid, _ = _scheduled(db, 2)
    db.update(vid, metadata={"short": {"file": "short.mp4", "title": "s", "hashtags": []}})
    db.set_status(vid, Status.PUBLISHED, "public")
    monkeypatch.setattr(pipeline.upload, "upload_short", lambda *a: pytest.fail("too late to schedule"))
    pipeline.run_once(cfg, db, llm, log=lambda s: None)
    pipeline.run_once(cfg, db, llm, log=lambda s: None)
    assert sum("Short was not uploaded" in (e["note"] or "") for e in db.events(vid)) == 1


# ================================================================ phase 5 of docs/project-audit/ACTION_PLAN.md

# ---------------------------------------------------------------- AUD-15: every logged call says which video and stage

def _live_client(cfg):
    from ytauto import llm as llm_mod
    from ytauto.schemas import VideoMetadata
    client = llm_mod.LLM.__new__(llm_mod.LLM)
    client.cfg, client.model, client.provider, client.client, client.cli = dataclasses.replace(cfg, dry_run=False), "m", "claude_code", None, "claude.exe"
    client._parse_cli = lambda *a, **k: VideoMetadata(titles=["T"], description="D", tags=[], thumbnail_texts=[])
    return client


def test_logged_calls_carry_the_video_and_stage(env, monkeypatch, tmp_path):
    import json
    from ytauto import llm as llm_mod
    from ytauto.schemas import VideoMetadata
    cfg, _, _ = env
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("YTAUTO_LLM_LOG", str(log))
    client = _live_client(cfg)
    with llm_mod.labels(video=7, stage="produce"):
        client.parse(system="s", prompt="p", schema=VideoMetadata, effort="m", fake=lambda: None)
    client.parse(system="s", prompt="p", schema=VideoMetadata, effort="m", fake=lambda: None)
    first, second = (json.loads(l) for l in log.read_text(encoding="utf-8").splitlines())
    assert (first["video"], first["stage"], first["call"]) == (7, "produce", "VideoMetadata")
    assert "video" not in second and "stage" not in second              # outside the block: no stale labels
    assert "prompt" not in first and "s" not in first.values()          # still never the prompt


def test_labels_follow_the_work_into_parallel_calls(env):
    from ytauto import llm as llm_mod
    cfg, _, _ = env
    live = dataclasses.replace(cfg, dry_run=False)
    live.settings["llm"]["parallel"] = 3
    with llm_mod.labels(video=4, stage="produce"):
        seen = llm_mod.parallel_map(live, lambda i: dict(llm_mod._LABELS.get()), range(5))
    assert seen == [{"video": 4, "stage": "produce"}] * 5


def test_each_pipeline_stage_labels_its_calls(env, monkeypatch):
    from ytauto import llm as llm_mod, pipeline
    cfg, db, llm = env
    vid = db.create_video(Status.BRIEF_APPROVED, pillar="how_it_works", title="t", premise="p", idea={})
    seen = []

    def write(cfg_, db_, llm_, v, **k):
        seen.append(dict(llm_mod._LABELS.get()))
        return 70.0
    monkeypatch.setattr(pipeline.scorer, "write_and_improve", write)
    pipeline.run_once(cfg, db, llm, log=lambda s: None)
    assert seen == [{"video": vid, "stage": "script"}]


def test_the_calls_command_sums_the_log_by_video_and_stage(env, monkeypatch, tmp_path, capsys):
    import json
    from ytauto import __main__ as cli
    log = tmp_path / "calls.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in [
        {"at": "x", "video": 7, "stage": "produce", "call": "ClipReviews", "secs": 60, "cost_usd": 0.5},
        {"at": "x", "video": 7, "stage": "produce", "call": "ClipReviews", "secs": 120, "cost_usd": 0.25},
        {"at": "x", "video": 8, "stage": "script", "call": "Script", "secs": 30, "cost_usd": 1.0, "error": "boom"},
        {"at": "x", "call": "ScoreCard", "secs": 6}]) + "\n", encoding="utf-8")
    monkeypatch.setenv("YTAUTO_LLM_LOG", str(log))
    monkeypatch.setattr(sys, "argv", ["ytauto", "calls", "--video", "7"])
    cli.main()
    out = capsys.readouterr().out
    assert "ClipReviews" in out and "Script" not in out
    row = next(l for l in out.splitlines() if "ClipReviews" in l).split()
    assert row[:5] == ["7", "produce", "ClipReviews", "2", "3.0"] and row[5] == "0.75"
    monkeypatch.setattr(sys, "argv", ["ytauto", "calls"])
    cli.main()
    out = capsys.readouterr().out
    assert "    -  -" in out and "ScoreCard" in out                       # lines from before the labels


# ================================================================ phase 6 of docs/project-audit/ACTION_PLAN.md

# ---------------------------------------------------------------- AUD-23: thresholds are settings, with today's values

def test_the_new_settings_ship_with_todays_values_and_are_validated(env):
    from ytauto import config
    from ytauto.stages import analytics, render, review
    cfg, _, _ = env
    s = cfg.settings
    assert {k: s["review"][k] for k in review.CHECK_DEFAULTS} == review.CHECK_DEFAULTS     # nothing changed by moving
    assert analytics.diagnosis_limits(cfg) == {"min_views": analytics.MIN_VIEWS, "min_impressions": analytics.MIN_IMPRESSIONS,
                                               "ctr_floor": analytics.CTR_FLOOR, "min_hours": analytics.MIN_HOURS}
    assert render.shot_seconds(cfg) == render.MAX_SHOT_SECONDS and s["llm"]["cli_timeout_minutes"] * 60 == 15 * 60
    bad = {**s, "review": {**s["review"], "max_card_share": 2}, "render": {**s["render"], "max_shot_seconds": 0},
           "analytics": {"min_views": "many"}}
    problems = " ".join(config.settings_problems(bad))
    assert "review.max_card_share is 2" in problems and "render.max_shot_seconds is 0" in problems
    assert "analytics.min_views must be a number" in problems


def test_changing_a_threshold_changes_the_behaviour(env, monkeypatch):
    import json
    from ytauto import llm as llm_mod
    from ytauto.stages import analytics, render
    from tests.test_pipeline import _good
    cfg, _, _ = env
    script = _good(cfg)
    timings = {"duration": 60.0, "lines": [{"start": 12.0 * i} for i in range(len(script.lines()))]}
    default = len(render.storyboard(script, timings, render.shot_seconds(cfg)))
    cfg.settings["render"]["max_shot_seconds"] = 2.0
    assert len(render.storyboard(script, timings, render.shot_seconds(cfg))) > default    # shorter shots, more of them
    now = datetime(2026, 11, 11, 18, tzinfo=timezone.utc)
    v, m = {"id": 1, "publish_at": "2026-11-01T15:00:00Z"}, {"views": 40, "relative_retention": []}
    assert any("only 40 views" in u for u in analytics.diagnose(v, m, None, now, analytics.diagnosis_limits(cfg))["unknown"])
    cfg.settings["analytics"] = {"min_views": 20}
    assert not any("views" in u for u in analytics.diagnose(v, m, None, now, analytics.diagnosis_limits(cfg))["unknown"])
    cfg.settings["llm"]["cli_timeout_minutes"] = 3

    def slow(args, **kw):
        assert kw["timeout"] == 180
        raise subprocess.TimeoutExpired(args, 180)
    monkeypatch.setattr(llm_mod.subprocess, "run", slow)
    client = llm_mod.LLM.__new__(llm_mod.LLM)
    client.cfg, client.model, client.provider, client.client, client.cli = cfg, "m", "claude_code", None, "claude.exe"
    from ytauto.schemas import VideoMetadata
    with pytest.raises(llm_mod.LLMError, match="within 3 minutes"):
        client._parse_cli("s", "p", VideoMetadata, "m")


# ---------------------------------------------------------------- AUD-14: produce in steps; AUD-33: title strategies

def _production(cfg, db, llm, tmp_path, live=True):
    from ytauto import pipeline
    from tests.test_pipeline import _good
    cfg = dataclasses.replace(cfg, dry_run=not live)
    script = _good(cfg)
    vid = db.create_video(Status.SCRIPT_APPROVED, pillar="how_it_works", title="t", premise="p", idea={},
                          script=script.model_dump())
    d = cfg.video_dir(vid)
    (d / "_review").mkdir(parents=True, exist_ok=True)
    n = len(script.lines())
    timings = {"duration": 10.0 * n, "lines": [{"index": i, "section": 0, "start": 10.0 * i, "end": 10.0 * i + 9} for i in range(n)]}
    return cfg, pipeline._Production(cfg, db, llm, db.get(vid), d, script, "sha", timings, [], d / "thumb_bg.jpg")


def _stub_footage(monkeypatch, held_lines=()):
    from ytauto import pipeline

    def make_shots(cfg, shots, d, llm, topic=""):
        for s in shots:
            s["origin"], s["source_key"] = ("held" if s["line"] in held_lines else "own"), f"clip{s['line']}"
        return []
    monkeypatch.setattr(pipeline.visual_plan, "check_new_clips", lambda *a: {})
    monkeypatch.setattr(pipeline.assets, "make_shots", make_shots)
    monkeypatch.setattr(pipeline.script_stage, "revisualize", lambda *a: 0)
    monkeypatch.setattr(pipeline.review, "footage", lambda *a: [])
    monkeypatch.setattr(pipeline.render, "render", lambda *a: pytest.fail("nothing may be rendered on this path"))


def test_live_produce_asks_for_flow_clips_when_stock_cant_show_a_line(env, monkeypatch, tmp_path):
    from ytauto import pipeline
    cfg, db, llm = env
    live, p = _production(cfg, db, llm, tmp_path)
    monkeypatch.setattr(pipeline, "_prepare", lambda *a: p)
    _stub_footage(monkeypatch, held_lines={2})
    asked = []
    monkeypatch.setattr(pipeline.visual_plan, "request_clips",
                        lambda cfg_, llm_, script, need, d, style: asked.append(need) or {i: {"approved": True} for i in need})
    assert pipeline.produce(live, db, llm, p.video) is False
    assert asked == [[2]] and db.get(p.video["id"])["status"] == Status.CLIPS_NEEDED
    assert (p.d / "_review" / "shots.json").exists()                     # what each shot used is saved for you


def test_live_produce_stops_before_rendering_when_the_planned_shots_fail(env, monkeypatch, tmp_path):
    from ytauto import pipeline
    cfg, db, llm = env
    live, p = _production(cfg, db, llm, tmp_path)
    monkeypatch.setattr(pipeline, "_prepare", lambda *a: p)
    _stub_footage(monkeypatch)
    judged = []

    def judge(p_, report, issues, rendered):
        judged.append(rendered)
        return ({"passed": False, "items": [{"id": "P3", "ok": False}]}, {"score": 55.0, "status": "PRELIMINARY", "errors": []},
                [{"id": "facts", "status": "PASS"}])
    monkeypatch.setattr(pipeline, "_judge", judge)
    assert pipeline.produce(live, db, llm, p.video) is False
    v = db.get(p.video["id"])
    assert judged == [False] and v["status"] == Status.QA_FAILED
    note = db.events(p.video["id"])[-1]["note"]
    assert "before the render, nothing rendered" in note and "P3" in note and "virality 55/100" in note


def test_every_videos_titles_record_their_strategy(env, monkeypatch, tmp_path):
    from ytauto import pipeline
    cfg, db, llm = env
    dry, p = _production(cfg, db, llm, tmp_path, live=False)          # no title locked for this video
    monkeypatch.setattr(pipeline.title_plan, "ensure", lambda *a: {
        "candidates": [{"index": 0, "title": "Plan title A", "strategy": "curiosity"},
                       {"index": 1, "title": "Plan title B", "strategy": "mystery"},
                       {"index": 2, "title": "Not offered", "strategy": "scale"}],
        "top5": [0, 1], "recommended": 0, "ab": []})
    monkeypatch.setattr(pipeline.shorts, "hashtags", lambda *a: {"long": [], "short": ["Shorts"]})
    monkeypatch.setattr(pipeline.metadata, "generate", lambda *a: {"titles": ["Metadata title"], "thumbnail_texts": ["X"],
                                                                    "thumbnail_query": "q", "description": "d", "tags": []})
    monkeypatch.setattr(pipeline.assets, "thumbnail_photo", lambda *a: True)
    monkeypatch.setattr(pipeline.thumbnail_plan, "ensure", lambda *a: {"concepts": [], "recommended": None, "ab": [], "top3": []})
    monkeypatch.setattr(pipeline.metadata, "thumbnails", lambda *a, **k: ["thumb_1.jpg"])
    monkeypatch.setattr(pipeline.review, "thumbnails", lambda *a: [])
    meta, issues = pipeline._package(p, [])
    assert meta["titles"][:2] == ["Plan title A", "Plan title B"]
    assert meta["title_strategies"] == {"Plan title A": "curiosity", "Plan title B": "mystery"}   # was {} without a lock


# ================================================================ phase 7 of docs/project-audit/ACTION_PLAN.md

# ---------------------------------------------------------------- AUD-16: whole recent lessons, from enough viewers

def _lessons(path, entries):
    path.write_text("# Lessons log\n\nOne entry per video review.\n" + "".join(
        f"\n## #{vid} Video {vid} (7d, 2026-11-1{vid})\n\n" + "\n".join(f"- {line}" for line in lines) + "\n"
        for vid, lines in entries), encoding="utf-8")


def _viewed(db, views):
    vid = db.create_video(Status.PUBLISHED, pillar="p", title="t", premise="p", idea={})
    db.save_metrics(vid, "7d", {"views": views})
    return vid


def test_the_writer_gets_whole_recent_lessons_from_enough_viewers(env):
    from ytauto.stages import analytics
    cfg, db, _ = env
    big, small, newest = _viewed(db, 152), _viewed(db, 66), _viewed(db, 300)
    long_line = "Open on the concrete problem, not the analogy. " * 50          # one entry of about 2,400 characters
    _lessons(analytics.lessons_file(), [(big, [long_line]), (small, ["From 66 viewers."]), (newest, ["Newest lesson."])])
    text = analytics.lessons_for_prompt(cfg, db)
    assert "Newest lesson." in text and "From 66 viewers." not in text     # under analytics.min_views: left out
    assert long_line.strip() not in text                                    # older one doesn't fit the 2,000 budget
    cfg.settings["analytics"]["lessons_chars"] = 5000
    text = analytics.lessons_for_prompt(cfg, db)
    assert text.index(f"## #{big}") < text.index(f"## #{newest}")           # whole entries, in time order
    assert long_line.strip() in text                                        # never cut mid-text
    cfg.settings["analytics"]["lessons_entries"] = 1
    assert f"## #{big}" not in analytics.lessons_for_prompt(cfg, db)


def test_the_newest_entry_goes_in_whole_even_past_the_budget(env):
    from ytauto.stages import analytics
    cfg, db, _ = env
    vid = _viewed(db, 152)
    lesson = "A long but real lesson. " * 120                                # past 2,000 characters on its own
    _lessons(analytics.lessons_file(), [(vid, [lesson])])
    assert lesson.strip() in analytics.lessons_for_prompt(cfg, db)
    assert "Lessons logged so far" in analytics.lessons_for_writer(cfg, db)


def test_no_lessons_are_written_from_too_few_viewers(env, monkeypatch):
    from ytauto.stages import analytics
    cfg, db, _ = env
    vid = db.create_video(Status.PUBLISHED, pillar="p", title="t", premise="p", idea={})
    db.update(vid, youtube_id="yt1", publish_at="2026-11-01T15:00:00Z", metadata={})
    db.save_metrics(vid, "7d", {"views": 66, "averageViewPercentage": 27.0})

    class NoCalls:
        def parse(self, **k):
            pytest.fail("no lessons from 66 viewers")
    path = analytics.review(cfg, db, db.get(vid), NoCalls())
    assert "No lessons written: 66 views" in path.read_text(encoding="utf-8")
    assert not analytics.lessons_file().exists()


def test_lines_that_become_explainer_cards_dont_stop_production(env, monkeypatch, tmp_path):
    """When every line without stock footage is better as a card, production goes on (the cards are drawn) instead of
    asking for Flow clips nobody should make."""
    from ytauto import pipeline
    cfg, db, llm = env
    live, p = _production(cfg, db, llm, tmp_path)
    monkeypatch.setattr(pipeline, "_prepare", lambda *a: p)
    _stub_footage(monkeypatch)
    calls = []

    def make_shots(cfg_, shots, d, llm_, topic=""):
        calls.append(1)
        for s in shots:   # round 1: line 2 has no footage; once its card exists it is covered
            s["origin"] = "held" if s["line"] == 2 and len(calls) == 1 else "graphic" if s["line"] == 2 else "own"
            s["source_key"] = f"clip{s['line']}"
        return []
    monkeypatch.setattr(pipeline.assets, "make_shots", make_shots)
    monkeypatch.setattr(pipeline.visual_plan, "request_clips",
                        lambda cfg_, llm_, script, need, d, style: {i: {"approved": False, "route": "graphic"} for i in need})
    monkeypatch.setattr(pipeline, "_judge", lambda p_, report, issues, rendered: (
        {"passed": False, "items": [{"id": "S2", "ok": False}]}, {"score": 50.0, "status": "PRELIMINARY", "errors": []}, []))
    pipeline.produce(live, db, llm, p.video)
    v = db.get(p.video["id"])
    assert v["status"] == Status.QA_FAILED and v["status"] != Status.CLIPS_NEEDED   # went on to the checks
    assert len(calls) == 2 and any("explainer cards instead of Flow clips" in line for line in p.log)

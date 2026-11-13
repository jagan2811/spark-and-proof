"""Phase 2 of docs/project-audit/ACTION_PLAN.md (AUD-27): tests for paths that had none, written before any refactor
touches them. Everything is faked: no Claude, no Google sign-in, no YouTube; ffmpeg only through the dry run."""
import dataclasses
import json
import subprocess
from types import SimpleNamespace

import pytest

from tests.test_pipeline import env  # noqa: F401
from ytauto import llm as llm_mod
from ytauto.db import Status
from ytauto.schemas import VideoMetadata

GOOD = {"titles": ["T"], "description": "D", "tags": ["x"], "thumbnail_texts": ["Y"]}


def _cli(cfg, monkeypatch, answer):
    """An LLM on the Claude Code path whose CLI run returns `answer` (a dict for stdout, a string, or an exception)."""
    def run(args, **kw):
        if isinstance(answer, BaseException):
            raise answer
        out = answer if isinstance(answer, str) else json.dumps(answer)
        return subprocess.CompletedProcess(args, 0, stdout=out, stderr="")
    monkeypatch.setattr(llm_mod.subprocess, "run", run)
    client = llm_mod.LLM.__new__(llm_mod.LLM)
    client.cfg, client.model, client.provider, client.client, client.cli = cfg, "m", "claude_code", None, "claude.exe"
    return client


# ---------------------------------------------------------------- Claude Code CLI answers

def test_an_older_cli_that_answers_in_text_still_parses(env, monkeypatch):
    cfg, _, _ = env
    client = _cli(cfg, monkeypatch, {"is_error": False, "result": "```json\n" + json.dumps(GOOD) + "\n```"})
    assert client._parse_cli("s", "p", VideoMetadata, "medium").titles == ["T"]


@pytest.mark.parametrize("answer, message", [
    ({"is_error": True, "result": "Claude usage limit reached"}, "usage limit reached; the pipeline retries"),
    ("Traceback: something broke", "returned no JSON"),
    ({"is_error": False, "result": "not json at all"}, "was not valid JSON"),
    ({"is_error": False, "structured_output": {"titles": "not a list"}}, "did not match VideoMetadata"),
    (subprocess.TimeoutExpired(["claude"], 900), "did not answer within 15 minutes"),
])
def test_every_bad_cli_answer_is_an_llm_error_never_a_result(env, monkeypatch, answer, message):
    cfg, _, _ = env
    client = _cli(cfg, monkeypatch, answer)
    with pytest.raises(llm_mod.LLMError, match=message):
        client._parse_cli("s", "p", VideoMetadata, "medium")


# ---------------------------------------------------------------- Claude API answers

def _api(cfg, respond):
    client = llm_mod.LLM.__new__(llm_mod.LLM)
    client.cfg, client.model, client.provider, client.cli = cfg, "m", "api", None
    client.client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(parse=respond)))
    return client


def _response(**kw):
    base = dict(stop_reason="end_turn", stop_details=None, parsed_output=VideoMetadata(**GOOD), _request_id="req_1",
                usage=SimpleNamespace(input_tokens=10, output_tokens=5))
    return SimpleNamespace(**(base | kw))


def test_an_api_answer_is_returned_with_its_usage(env):
    cfg, _, _ = env
    seen = {}

    def respond(**kw):
        seen.update(kw)
        return _response()
    out = _api(cfg, respond)._parse_api("s", "p", VideoMetadata, "high")
    assert out.titles == ["T"] and seen["output_config"] == {"effort": "high"} and seen["fallbacks"] == "default"
    assert llm_mod._USAGE.value == {"input_tokens": 10, "output_tokens": 5}


@pytest.mark.parametrize("response, message", [
    (dict(stop_reason="refusal", stop_details=SimpleNamespace(category="cyber"), parsed_output=None), r"declined \(category: cyber\)"),
    (dict(stop_reason="max_tokens", parsed_output=None), "max_tokens"),
    (dict(parsed_output=None), "No structured output"),
])
def test_every_unusable_api_answer_is_an_llm_error(env, response, message):
    cfg, _, _ = env
    with pytest.raises(llm_mod.LLMError, match=message):
        _api(cfg, lambda **kw: _response(**response))._parse_api("s", "p", VideoMetadata, "high")


def test_api_rate_limits_and_outages_are_llm_errors(env):
    import anthropic
    cfg, _, _ = env
    # Duck-typed request/response: the SDK's HTTP package name changes between releases (httpx, httpx2).
    request = SimpleNamespace(method="POST", url="https://api.anthropic.com/v1/messages")
    response = SimpleNamespace(request=request, status_code=429, headers={"retry-after": "7"})
    limited = anthropic.RateLimitError("slow down", response=response, body=None)

    def raise_(e):
        def respond(**kw):
            raise e
        return respond
    with pytest.raises(llm_mod.LLMError, match="retry after 7s"):
        _api(cfg, raise_(limited))._parse_api("s", "p", VideoMetadata, "high")
    with pytest.raises(llm_mod.LLMError, match="Could not reach the Claude API"):
        _api(cfg, raise_(anthropic.APIConnectionError(request=request)))._parse_api("s", "p", VideoMetadata, "high")


# ---------------------------------------------------------------- LLM.parse: retries and outages

def _live(cfg, attempts):
    """A live (not dry-run) client whose provider call takes the next item of `attempts` (an exception or a result)."""
    client = llm_mod.LLM.__new__(llm_mod.LLM)
    client.cfg, client.model, client.provider, client.client, client.cli = dataclasses.replace(cfg, dry_run=False), "m", "claude_code", None, "claude.exe"
    calls = []

    def call(*a, **k):
        calls.append(1)
        item = attempts[min(len(calls), len(attempts)) - 1]
        if isinstance(item, BaseException):
            raise item
        return item
    client._parse_cli = call
    return client, calls


def test_a_malformed_answer_is_retried_once_then_fails(env):
    cfg, _, _ = env
    ok = VideoMetadata(**GOOD)
    client, calls = _live(cfg, [llm_mod.LLMError("Claude Code returned no JSON (exit 1)"), ok])
    assert client.parse(system="s", prompt="p", schema=VideoMetadata, effort="m", fake=lambda: None) is ok and len(calls) == 2
    client, calls = _live(cfg, [llm_mod.LLMError("Claude Code returned no JSON (exit 1)")])
    with pytest.raises(llm_mod.LLMError, match="no JSON"):
        client.parse(system="s", prompt="p", schema=VideoMetadata, effort="m", fake=lambda: None)
    assert len(calls) == 2                                             # one retry, not a loop


def test_a_network_outage_is_waited_out_then_given_up(env, monkeypatch):
    cfg, _, _ = env
    clock = [1000.0]
    monkeypatch.setattr(llm_mod.time, "time", lambda: clock[0])
    monkeypatch.setattr(llm_mod.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    ok = VideoMetadata(**GOOD)
    client, calls = _live(cfg, [llm_mod.LLMError("Could not reach the Claude API")] * 3 + [ok])
    assert client.parse(system="s", prompt="p", schema=VideoMetadata, effort="m", fake=lambda: None) is ok
    assert len(calls) == 4                                             # back once the network is
    client, calls = _live(cfg, [llm_mod.LLMError("Could not reach the Claude API")])
    with pytest.raises(llm_mod.LLMError, match="Could not reach"):
        client.parse(system="s", prompt="p", schema=VideoMetadata, effort="m", fake=lambda: None)
    assert 25 <= len(calls) <= 35                                      # about 15 minutes at 30 s apart, then it stops


def test_a_real_error_is_not_retried(env):
    cfg, _, _ = env
    client, calls = _live(cfg, [llm_mod.LLMError("Claude Code error: invalid model")])
    with pytest.raises(llm_mod.LLMError, match="invalid model"):
        client.parse(system="s", prompt="p", schema=VideoMetadata, effort="m", fake=lambda: None)
    assert len(calls) == 1


# ---------------------------------------------------------------- YouTube sign-in

class _Creds:
    def __init__(self, valid=True, expired=False, refresh_error=None):
        self.valid, self.expired, self.refresh_token, self.refresh_error = valid, expired, "r", refresh_error

    def refresh(self, request):
        if self.refresh_error:
            raise self.refresh_error
        self.valid, self.expired = True, False

    def to_json(self):
        return json.dumps({"token": "t"})


def _auth(monkeypatch, tmp_path, saved, flow_creds=None):
    from ytauto import youtube_auth as ya
    token, secret = tmp_path / "token.json", tmp_path / "client_secret.json"
    if saved is not None:
        token.write_text("{}")
    secret.write_text("{}")
    monkeypatch.setattr(ya, "TOKEN", token)
    monkeypatch.setattr(ya, "CLIENT_SECRET", secret)
    monkeypatch.setattr(ya.Credentials, "from_authorized_user_file", classmethod(lambda cls, *a: saved))
    logins = []

    class Flow:
        def run_local_server(self, port):
            logins.append(port)
            return flow_creds
    monkeypatch.setattr(ya.InstalledAppFlow, "from_client_secrets_file", classmethod(lambda cls, *a: Flow()))
    return ya, token, logins


def test_an_expired_token_is_refreshed_and_saved(monkeypatch, tmp_path):
    saved = _Creds(valid=False, expired=True)
    ya, token, logins = _auth(monkeypatch, tmp_path, saved)
    assert ya.credentials() is saved and saved.valid and not logins
    assert json.loads(token.read_text()) == {"token": "t"}


def test_a_revoked_token_needs_a_new_login_only_when_asked(monkeypatch, tmp_path):
    from google.auth.exceptions import RefreshError
    fresh = _Creds()
    ya, token, logins = _auth(monkeypatch, tmp_path, _Creds(valid=False, expired=True, refresh_error=RefreshError("invalid_grant")), fresh)
    with pytest.raises(RefreshError):
        ya.credentials()                                               # a scheduled run never opens a browser
    assert not logins
    assert ya.credentials(interactive=True) is fresh and logins        # auth-youtube does


def test_no_token_tells_you_to_sign_in(monkeypatch, tmp_path):
    ya, _, logins = _auth(monkeypatch, tmp_path, None)
    with pytest.raises(RuntimeError, match="auth-youtube"):
        ya.credentials()
    assert not logins


# ---------------------------------------------------------------- failures inside a run

def _approved_script(cfg, db, llm):
    """A video carried through the dry run to SCRIPT_APPROVED (as in test_full_dry_run)."""
    from ytauto import approvals, pipeline
    from ytauto.stages import ideas
    vid = ideas.propose(cfg, db, llm)[0]
    for _ in range(2):
        approvals.approve(db, vid)
        pipeline.run_once(cfg, db, llm, log=lambda s: None)
    approvals.approve(db, vid)
    assert db.get(vid)["status"] == Status.SCRIPT_APPROVED
    return vid


def test_a_render_that_fails_leaves_no_publishable_file(env, monkeypatch):
    from ytauto import pipeline, publishing
    cfg, db, llm = env
    vid = _approved_script(cfg, db, llm)
    d = cfg.video_dir(vid)
    (d / "final.mp4").write_bytes(b"an older render")

    def ffmpeg_fails(*a, **k):
        raise RuntimeError("ffmpeg failed (1): Invalid data found when processing input")
    monkeypatch.setattr(pipeline.render, "render", ffmpeg_fails)
    pipeline.run_once(cfg, db, llm, log=lambda s: None)
    v = db.get(vid)
    assert v["status"] == Status.SCRIPT_APPROVED                       # nothing moved forward
    assert db.error_streak(vid, "produce") == 1 and "Invalid data" in db.events(vid)[-1]["note"]
    assert json.loads((d / "_review" / "render.json").read_text())["status"] == "rendering"
    assert "did not finish" in publishing.render_problem(d, v)         # the old file can't be approved or uploaded


def test_a_narration_failure_saves_no_timings(env, monkeypatch):
    from ytauto import pipeline
    cfg, db, llm = env
    vid = _approved_script(cfg, db, llm)

    def tts_fails(*a, **k):
        raise RuntimeError("Kokoro model files missing in models/kokoro")
    monkeypatch.setattr(pipeline.voice, "synthesize", tts_fails)
    pipeline.run_once(cfg, db, llm, log=lambda s: None)
    v = db.get(vid)
    assert v["status"] == Status.SCRIPT_APPROVED and not v.get("timings")
    assert "Kokoro model files missing" in db.events(vid)[-1]["note"]
    assert not (cfg.video_dir(vid) / "voice.mp3").exists()


def test_a_failed_research_still_gives_a_brief_that_says_so(env, monkeypatch):
    from ytauto import pipeline
    from ytauto.stages import research
    cfg, db, llm = env
    cfg.settings["scoring"]["judge_retries"] = 0
    vid = db.create_video(Status.IDEA_APPROVED, pillar="how_it_works", title="t", premise="p", idea={})

    def search_fails(*a, **k):
        raise llm_mod.LLMError("Claude Code error: usage limit reached")
    monkeypatch.setattr(research, "run", search_fails)
    pipeline.run_once(cfg, db, llm, log=lambda s: None)
    assert db.get(vid)["status"] == Status.BRIEF_READY and (cfg.video_dir(vid) / "brief.md").exists()
    notes = " ".join(e["note"] or "" for e in db.events(vid))
    assert "web research: 0 source(s)" in notes and "failed" in notes
    assert "research: Web research failed" in notes                    # the brief's problems name it for you
    assert not (cfg.video_dir(vid) / "research.json").exists()        # nothing cached: `research <id>` tries again

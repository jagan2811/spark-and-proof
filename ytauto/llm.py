"""Thin wrapper over Claude: structured output, effort, refusal fallback.

Two providers (config/settings.yaml -> llm.provider):
- "api": the Claude API via the Anthropic SDK (needs ANTHROPIC_API_KEY or `ant auth login`; billed per use).
- "claude_code": the Claude Code CLI in print mode, signed in with a Claude Pro/Max subscription
  (no API bill; counts against the plan's usage limits).

In DRY_RUN mode no request is sent; each call returns the caller's `fake()` instead.
"""
from __future__ import annotations

import base64
import contextlib
import contextvars
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, TypeVar

import anthropic
from pydantic import BaseModel, ValidationError

from .config import ROOT, Config

T = TypeVar("T", bound=BaseModel)

# Server-side refusal fallback: on a policy decline the API re-runs the request
# on a fallback model chosen by refusal category, inside the same call.
FALLBACK_BETA = "server-side-fallback-2026-07-01"
CLI_TIMEOUT_S = 15 * 60   # default; llm.cli_timeout_minutes in settings.yaml
NET_OUTAGE_WAIT_S = 15 * 60   # how long a network outage is waited out before a call fails
MALFORMED = re.compile(r"returned no JSON|was not valid JSON|did not match|No structured output")   # worth one retry
NETWORK_ERROR = re.compile(r"ENOTFOUND|ECONNRESET|ETIMEDOUT|ECONNREFUSED|EAI_AGAIN|can't reach|could not reach|"
                           r"connection error|network", re.I)


_USAGE = threading.local()   # tokens and cost of this thread's last call (calls run in parallel)

# What the calls being made are for (video id, stage), added to every line of the call log so cost and time can be
# measured per video and per stage. Set by the pipeline and the CLI; carried into parallel_map's threads.
_LABELS: contextvars.ContextVar[dict] = contextvars.ContextVar("llm_labels", default={})


@contextlib.contextmanager
def labels(**values):
    """Label the Claude calls made inside this block in llm_times.jsonl, e.g. labels(video=7, stage="produce")."""
    token = _LABELS.set({**_LABELS.get(), **{k: v for k, v in values.items() if v is not None}})
    try:
        yield
    finally:
        _LABELS.reset(token)


class LLMError(RuntimeError):
    pass


def parallel_map(cfg: Config, fn: Callable, items) -> list:
    """fn over items with up to llm.parallel calls at once (results in order). Claude calls spend their time waiting
    on the model, so independent ones overlap; 1 turns this off."""
    items = list(items)
    workers = max(1, min(int(cfg.settings["llm"].get("parallel", 3)), len(items) or 1))
    if workers == 1 or cfg.dry_run:
        return [fn(i) for i in items]
    # Each item runs in a copy of the caller's context, so the call-log labels follow the work into the threads.
    tasks = [(contextvars.copy_context(), i) for i in items]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda task: task[0].run(fn, task[1]), tasks))


def _log_time(effort: str, seconds: float, chars: int, images: int, schema: str = "", usage: dict | None = None,
              error: str = "") -> None:
    """One line per call in llm_times.jsonl (project root, or YTAUTO_LLM_LOG): when, which video and stage it was
    for, what was asked (the answer's schema), how long it took, the tokens and cost the provider reported, and the
    error if it failed. Never the prompt."""
    path = os.environ.get("YTAUTO_LLM_LOG") or (None if os.environ.get("PYTEST_CURRENT_TEST") else ROOT / "llm_times.jsonl")
    if path is None:   # tests must not write into the project's log
        return
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"), **_LABELS.get(), "call": schema, "secs": round(seconds, 1),
                                "effort": effort, "chars": chars, "images": images, **(usage or {}),
                                **({"error": error[:200]} if error else {})}) + "\n")
    except OSError:
        pass


def call_summary(video: int | None = None, path: Path | None = None) -> str:
    """llm_times.jsonl grouped by video, stage and call: how many, minutes, cost and errors, most expensive first.
    Lines written before the labels existed show "-" for video and stage."""
    path = path or Path(os.environ.get("YTAUTO_LLM_LOG") or ROOT / "llm_times.jsonl")
    if not path.exists():
        return f"No call log at {path} yet."
    groups: dict[tuple, list] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if video is not None and r.get("video") != video:
            continue
        g = groups.setdefault((r.get("video", "-"), r.get("stage", "-"), r.get("call") or "?"), [0, 0.0, 0.0, 0])
        g[0] += 1
        g[1] += r.get("secs") or 0
        g[2] += r.get("cost_usd") or 0
        g[3] += bool(r.get("error"))
    if not groups:
        return f"No calls logged for video {video}."
    rows = [f"{'video':>5}  {'stage':<10} {'call':<22} {'calls':>5} {'minutes':>8} {'cost $':>7} {'errors':>6}"]
    for (v, stage, call), (n, secs, cost, errors) in sorted(groups.items(), key=lambda kv: -kv[1][2]):
        rows.append(f"{v!s:>5}  {stage!s:<10} {call:<22} {n:>5} {secs / 60:>8.1f} {cost:>7.2f} {errors:>6}")
    n, secs, cost = (sum(g[k] for g in groups.values()) for k in (0, 1, 2))
    rows.append(f"{'':>5}  {'total':<10} {'':<22} {n:>5} {secs / 60:>8.1f} {cost:>7.2f}")
    return "\n".join(rows)


def find_claude_cli(configured: str = "") -> str:
    """The `claude` executable: the configured path, then PATH, then the official installer's
    location, then the newest copy bundled with the Claude desktop app."""
    candidates = [configured] if configured else []
    candidates.append(shutil.which("claude") or "")
    home = Path.home()
    candidates += [str(home / ".local" / "bin" / "claude.exe"), str(home / ".local" / "bin" / "claude")]
    bundled = sorted(
        Path(os.environ.get("APPDATA", home / "AppData" / "Roaming")).glob("Claude/claude-code/*/*/claude.exe"),
        key=lambda p: [int(x) if x.isdigit() else 0 for x in p.parent.parent.name.split(".")],
    )
    candidates += [str(p) for p in reversed(bundled)]
    for c in candidates:
        if c and Path(c).is_file():
            return c
    raise LLMError("Claude Code CLI not found. Install it (see README: 'Use your Claude Pro plan') "
                   "or set llm.claude_cli in config/settings.yaml.")


def _json_schema(schema: type[BaseModel]) -> dict:
    """The schema in the form structured outputs accept (same transform the SDK applies)."""
    try:
        from anthropic.lib._parse._transform import transform_schema
        return transform_schema(schema)
    except ImportError:  # private helper moved: fall back to Pydantic's own schema
        return schema.model_json_schema()


class LLM:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        s = cfg.settings["llm"]
        self.model = s["model"]
        self.provider = s.get("provider", "api")
        self.client = None
        self.cli = None
        if cfg.dry_run:
            return
        if self.provider == "api":
            self.client = anthropic.Anthropic()
        elif self.provider == "claude_code":
            self.cli = find_claude_cli(s.get("claude_cli", ""))
        else:
            raise LLMError(f"Unknown llm.provider '{self.provider}': use 'api' or 'claude_code'")

    def parse(self, *, system: str, prompt: str, schema: type[T], effort: str, fake: Callable[[], T],
              images: list[Path] | None = None, web: bool = False) -> T:
        """`images` (JPEG/PNG files) are shown to the model with the prompt, e.g. frames to review. `web` lets the model
        search the web and read pages while answering (research only; Claude Code provider)."""
        if self.cfg.dry_run:
            return fake()
        if web and not self.cli:
            raise LLMError("Web research needs llm.provider: claude_code (the API path has no web tools configured)")
        deadline, retried = time.time() + NET_OUTAGE_WAIT_S, False
        while True:   # a dropped connection is waited out instead of failing hours of work
            try:
                began = time.time()
                _USAGE.value = {}
                out = (self._parse_cli(system, prompt, schema, effort, images or [], web) if self.cli
                       else self._parse_api(system, prompt, schema, effort, images or []))
                _log_time(effort, time.time() - began, len(prompt), len(images or []), schema.__name__, getattr(_USAGE, 'value', {}))
                return out
            except LLMError as e:
                _log_time(effort, time.time() - began, len(prompt), len(images or []), schema.__name__, error=str(e))
                if MALFORMED.search(str(e)) and not retried:
                    retried = True
                    continue
                if not NETWORK_ERROR.search(str(e)) or time.time() > deadline:
                    raise
                time.sleep(30)

    def _parse_api(self, system: str, prompt: str, schema: type[T], effort: str, images: list[Path] = ()) -> T:
        content: list[dict] | str = prompt
        if images:
            content = [{"type": "image", "source": {"type": "base64", "data": base64.b64encode(p.read_bytes()).decode(),
                                                    "media_type": "image/png" if p.suffix == ".png" else "image/jpeg"}}
                       for p in images] + [{"type": "text", "text": prompt}]
        try:
            response = self.client.beta.messages.parse(
                model=self.model,
                max_tokens=20000,
                system=system,
                messages=[{"role": "user", "content": content}],
                output_format=schema,
                output_config={"effort": effort},
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except anthropic.RateLimitError as e:
            raise LLMError(f"Rate limited; retry after {e.response.headers.get('retry-after', '?')}s") from e
        except anthropic.APIStatusError as e:
            raise LLMError(f"Claude API error {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise LLMError("Could not reach the Claude API") from e

        u = getattr(response, "usage", None)
        _USAGE.value = {"input_tokens": getattr(u, "input_tokens", None), "output_tokens": getattr(u, "output_tokens", None)}
        if response.stop_reason == "refusal":
            category = response.stop_details.category if response.stop_details else None
            raise LLMError(f"Request declined (category: {category}); request id {response._request_id}")
        if response.stop_reason == "max_tokens":
            raise LLMError(f"Output hit max_tokens; request id {response._request_id}")
        if response.parsed_output is None:
            raise LLMError(f"No structured output returned; request id {response._request_id}")
        return response.parsed_output

    def _parse_cli(self, system: str, prompt: str, schema: type[T], effort: str, images: list[Path] = (),
                   web: bool = False) -> T:
        """One non-interactive Claude Code turn: no MCP, no saved session, JSON-schema output, and no tools
        except Read when there are images (copied into the empty working directory for it to open)."""
        # The system prompt (channel rules and the style guide, 15,000+ characters) goes in a file, not on the command
        # line: Windows caps a whole command line at 32,767 characters. The prompt itself goes on stdin.
        args = [
            self.cli, "-p",
            "--output-format", "json",
            "--json-schema", json.dumps(_json_schema(schema)),
            "--system-prompt-file", "",   # filled in below, once the file exists
            "--model", self.model,
            "--effort", effort,
            "--tools", ",".join(tools := (["Read"] if images else []) + (["WebSearch", "WebFetch"] if web else [])),
            *(["--allowedTools", ",".join(tools)] if tools else []),
            "--strict-mcp-config",
            "--no-session-persistence",
        ]
        # Without these, the CLI would bill an API key instead of the subscription.
        env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
        # Two folders: the working directory stays empty (no project files or CLAUDE.md pulled in, only the images);
        # the system prompt file sits outside it.
        timeout = int(self.cfg.settings["llm"].get("cli_timeout_minutes") or CLI_TIMEOUT_S // 60) * 60
        with tempfile.TemporaryDirectory() as workdir, tempfile.TemporaryDirectory() as private:
            system_file = Path(private) / "system_prompt.txt"
            system_file.write_text(system, encoding="utf-8")
            args[args.index("--system-prompt-file") + 1] = str(system_file)
            if images:
                names = []
                for i, p in enumerate(images):
                    names.append(f"image_{i:02d}{p.suffix}")
                    shutil.copyfile(p, Path(workdir) / names[-1])
                prompt += ("\n\nThe images are files in the current directory. Open every one with the Read tool "
                           "before answering: " + ", ".join(names))
            try:
                proc = subprocess.run(args, input=prompt, capture_output=True, text=True, encoding="utf-8",
                                      errors="replace", env=env, cwd=workdir, timeout=timeout)
            except subprocess.TimeoutExpired as e:
                raise LLMError(f"Claude Code did not answer within {timeout // 60} minutes") from e
        try:
            out = json.loads(proc.stdout)
        except json.JSONDecodeError:
            raise LLMError(f"Claude Code returned no JSON (exit {proc.returncode}): {(proc.stderr or proc.stdout)[-500:]}")
        u = out.get("usage") or {}
        _USAGE.value = {"input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens"),
                          "cache_read_tokens": u.get("cache_read_input_tokens"), "cost_usd": out.get("total_cost_usd")}
        if out.get("is_error"):
            msg = str(out.get("result", "unknown error"))
            if "login" in msg.lower():
                msg += " -> sign in once: run `claude`, then /login, and choose your Claude Pro account."
            elif "limit" in msg.lower():
                msg += " -> Pro usage limit reached; the pipeline retries on the next run."
            raise LLMError(f"Claude Code error: {msg}")

        payload = out.get("structured_output")
        if payload is None:   # older CLIs return the JSON as text
            text = str(out.get("result", "")).strip()
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
            try:
                payload = json.loads(text)
            except json.JSONDecodeError as e:
                raise LLMError(f"Claude Code answer was not valid JSON: {text[:300]}") from e
        try:
            return schema.model_validate(payload)
        except ValidationError as e:
            raise LLMError(f"Claude Code answer did not match {schema.__name__}: {e}") from e

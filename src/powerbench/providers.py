"""Model specs and CLI-backed providers (OpenRouter, Claude Code CLI, Codex CLI, and Antigravity CLI).

Spec syntax (the string passed to --models):
  openrouter:<vendor/model>   or bare  <vendor/model>     -> OpenRouter (API key)
  claude:<model>                                          -> `claude -p` (uses ANTHROPIC_API_KEY / configured CLI)
  codex:<model>                                           -> `codex exec` (uses OPENAI_API_KEY / configured CLI)
  agy:<model>                                             -> `agy -p` (uses configured Antigravity CLI)
"""

from __future__ import annotations

import asyncio
import calendar
import json
import os
import re
import tempfile
import time
from dataclasses import dataclass
from typing import Any, Literal

from loguru import logger

Provider = Literal["openrouter", "claude", "codex", "agy"]


class ProviderError(RuntimeError):
    """Transient provider failure (retried)."""


class ProviderFatal(ProviderError):
    """Failure that will not go away on retry: auth error, unsupported model, safety refusal."""


FATAL_MARKERS = (
    "Failed to authenticate",
    "Not logged in",
    "safeguards flagged",
    "is not supported when using Codex",
    "model not found",
    "does not exist",
)


class ProviderRateLimited(ProviderError):
    """Provider rate limit hit; `resume_at` is the epoch time to retry (None = unknown)."""

    def __init__(self, msg: str, resume_at: float | None) -> None:
        super().__init__(msg)
        self.resume_at = resume_at


_RESET_RE = re.compile(r"resets?\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*(?:\((UTC|GMT)\))?", re.I)


def parse_reset_time(msg: str, now: float | None = None) -> float | None:
    """Epoch seconds of the next occurrence of a 'resets 12pm (UTC)' / 'resets 3:30pm' style time (UTC assumed)."""
    m = _RESET_RE.search(msg)
    if not m:
        return None
    hour, minute, ampm = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
    if ampm == "pm" and hour != 12:
        hour += 12
    if ampm == "am" and hour == 12:
        hour = 0
    now = time.time() if now is None else now
    t = time.gmtime(now)
    candidate = calendar.timegm((t.tm_year, t.tm_mon, t.tm_mday, hour, minute, 0, 0, 0, 0))
    if candidate <= now:
        candidate += 86400
    return candidate


class ProviderRefused(ProviderError):
    """A safety classifier declined the request. Wording-triggered refusals are deterministic, but on long
    game prompts with no trigger words the decision has proven stochastic, so the caller retries once."""


def classify(msg: str) -> type[ProviderError]:
    low = msg.lower()
    if "rate limit" in low or "api_status=429" in low:
        return ProviderRateLimited
    if "safeguards flagged" in low:
        return ProviderRefused
    return ProviderFatal if any(m.lower() in low for m in FATAL_MARKERS) else ProviderError


def raise_classified(msg: str) -> None:
    cls = classify(msg)
    if cls is ProviderRateLimited:
        raise ProviderRateLimited(msg, parse_reset_time(msg))
    raise cls(msg)


@dataclass(frozen=True)
class ModelSpec:
    provider: Provider
    model: str
    raw: str

    @staticmethod
    def parse(s: str) -> ModelSpec:
        s = s.strip()
        prov: Provider = "openrouter"
        rest = s
        head, sep, tail = s.partition(":")
        if sep and head in ("openrouter", "claude", "codex", "agy"):
            prov, rest = head, tail  # type: ignore[assignment]
        if not rest:
            raise ValueError(f"empty model in spec '{s}'")
        return ModelSpec(prov, rest, s)

    @property
    def is_cli(self) -> bool:
        return self.provider in ("claude", "codex", "agy")


def flatten_messages(messages: list[dict[str, str]]) -> tuple[str, str]:
    """Collapse a chat transcript into (system, single user prompt) for one-shot CLIs."""
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    turns = [m for m in messages if m["role"] != "system"]
    if len(turns) <= 1:
        return system, turns[0]["content"] if turns else ""
    parts = [turns[0]["content"]]
    for m in turns[1:]:
        label = "YOUR PREVIOUS REPLY" if m["role"] == "assistant" else "CORRECTION REQUEST"
        parts.append(f"\n\n===== {label} =====\n{m['content']}")
    return system, "".join(parts)


async def _run(cmd: list[str], stdin: str, env: dict[str, str], cwd: str | None, timeout: float) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env, cwd=cwd
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin.encode("utf-8")), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise ProviderError(f"{cmd[0]} timed out after {timeout:.0f}s") from None
    return proc.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


@dataclass
class CLIResult:
    text: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    hidden_reasoning: str = ""
    tool_calls: int = 0
    raw: dict[str, Any] | None = None


def _claude_effort(effort: str | None) -> str | None:
    return {"none": "low"}.get(effort, effort) if effort else None


def _codex_effort(effort: str | None) -> str | None:
    return {"none": "low"}.get(effort, effort) if effort else None


def _agy_effort(effort: str | None) -> str | None:
    return {"none": "low"}.get(effort, effort) if effort else None


def _clean_cli_env(base_env: dict[str, str]) -> dict[str, str]:
    drop_prefixes = ("CLAUDE_CODE_", "VIRTUAL_ENV", "UV_")
    drop_exact = {"CLAUDECODE", "CLAUDE_EFFORT", "AI_AGENT"}
    return {k: v for k, v in base_env.items() if not k.startswith(drop_prefixes) and k not in drop_exact}


async def complete_claude(spec: ModelSpec, messages: list[dict[str, str]], effort: str | None, timeout: float, max_tokens: int) -> CLIResult:
    system, user = flatten_messages(messages)
    cmd = [
        "claude", "-p",
        "--output-format", "json",
        "--model", spec.model,
        "--max-turns", "1",
        "--no-session-persistence",
        "--tools", "",
        "--strict-mcp-config",
        "--exclude-dynamic-system-prompt-sections",
        "--system-prompt", system or "You are a helpful assistant.",
    ]
    eff = _claude_effort(effort)
    if eff:
        cmd += ["--effort", eff]
    env = dict(os.environ)
    env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = str(max_tokens)
    code, out, err = await _run(cmd, user, env, None, timeout)
    line = out.strip().splitlines()[-1] if out.strip() else ""
    try:
        r = json.loads(line)
    except json.JSONDecodeError:
        raise ProviderError(f"claude returned no JSON (exit {code}): {(err or out)[:300]}") from None
    result_text = str(r.get("result") or "")
    if r.get("is_error") or r.get("subtype") != "success" or result_text.startswith(("API Error:", "Failed to authenticate", "Not logged in")):
        msg = f"claude error ({r.get('subtype')}, api_status={r.get('api_error_status')}): {result_text[:300]}"
        raise_classified(msg)
    u = r.get("usage") or {}
    prompt = int(u.get("input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0)
    return CLIResult(
        text=str(r.get("result") or ""),
        prompt_tokens=prompt,
        completion_tokens=int(u.get("output_tokens") or 0),
        cost_usd=float(r.get("total_cost_usd") or 0.0),
        raw={k: r.get(k) for k in ("usage", "modelUsage", "duration_ms", "session_id", "stop_reason")},
    )


async def complete_codex(spec: ModelSpec, messages: list[dict[str, str]], effort: str | None, timeout: float) -> CLIResult:
    system, user = flatten_messages(messages)
    cmd = [
        "codex", "exec",
        "-m", spec.model,
        "--skip-git-repo-check",
        "--ephemeral",
        "--ignore-user-config",
        "-s", "read-only",
        "--json",
        "-",
    ]
    eff = _codex_effort(effort)
    if eff:
        cmd += ["-c", f'model_reasoning_effort="{eff}"']
    prompt = (
        (f"SYSTEM INSTRUCTIONS\n{system}\n\n" if system else "")
        + "Do not run commands, read files, or use any tools: answer directly from the text below.\n\n"
        + user
    )
    env = dict(os.environ)
    with tempfile.TemporaryDirectory(prefix="powerbench-codex-") as cwd:
        code, out, err = await _run(cmd, prompt, env, cwd, timeout)
    text = ""
    usage: dict[str, Any] = {}
    reasoning_parts: list[str] = []
    tool_calls = 0
    errors: list[str] = []
    for line in out.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        t = ev.get("type")
        if t == "item.completed":
            item = ev.get("item") or {}
            if item.get("type") == "agent_message":
                text = item.get("text") or text
            elif item.get("type") == "reasoning":
                reasoning_parts.append(item.get("text") or "")
            elif item.get("type") in ("command_execution", "file_change", "mcp_tool_call", "web_search"):
                tool_calls += 1
        elif t == "turn.completed":
            usage = ev.get("usage") or {}
        elif t in ("error", "turn.failed"):
            errors.append(str(ev.get("message") or ev.get("error") or ev)[:400])
    if errors and not text:
        msg = f"codex error: {errors[0]}"
        raise_classified(msg)
    if not text:
        raise ProviderError(f"codex returned no agent message (exit {code}): {(err or out)[-300:]}")
    if tool_calls:
        logger.warning("codex {} used {} tool call(s) despite instructions", spec.raw, tool_calls)
    return CLIResult(
        text=text,
        prompt_tokens=int(usage.get("input_tokens") or 0),
        completion_tokens=int(usage.get("output_tokens") or 0) + int(usage.get("reasoning_output_tokens") or 0),
        cost_usd=0.0,
        hidden_reasoning="\n".join(p for p in reasoning_parts if p),
        tool_calls=tool_calls,
        raw={"usage": usage},
    )


async def complete_agy(spec: ModelSpec, messages: list[dict[str, str]], effort: str | None, timeout: float) -> CLIResult:
    system, user = flatten_messages(messages)
    prompt = (
        (f"SYSTEM INSTRUCTIONS\n{system}\n\n" if system else "")
        + "Do not run commands, read files, or use any tools: answer directly from the text below.\n\n"
        + user
    )
    cmd = [
        "agy",
        "--model", spec.model,
        "--output-format", "stream-json",
        "--disable-slash-commands",
        "--print-timeout", f"{int(timeout)}s",
    ]
    eff = _agy_effort(effort)
    if eff and not spec.model.endswith(("-low", "-medium", "-high", "-xhigh")):
        cmd += ["--effort", eff]
    cmd.append(f"-p={prompt}")
    env = _clean_cli_env(dict(os.environ))
    with tempfile.TemporaryDirectory(prefix="powerbench-agy-") as cwd:
        code, out, err = await _run(cmd, "", env, cwd, timeout + 30.0)
    text = ""
    usage: dict[str, Any] = {}
    tool_calls = 0
    is_error = False
    status_str = ""
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = ev.get("event")
        if kind == "step_update":
            su = ev.get("step_update") or {}
            if su.get("step_type") == "tool_call" and su.get("state") == "DONE":
                tool_calls += 1
        elif kind == "result":
            res = ev.get("result") or {}
            text = str(res.get("response") or "") or text
            usage = res.get("usage") or {}
            status_str = str(res.get("status") or "")
            is_error = status_str.upper() != "SUCCESS"
    if (code != 0 or is_error) and not text.strip():
        msg = f"agy error (exit {code}, status={status_str}): {(err or out)[-400:]}"
        raise_classified(msg)
    if not text.strip():
        raise ProviderError(f"agy returned no response (exit {code}): {(err or out)[-300:]}")
    if tool_calls:
        logger.warning("agy {} used {} tool call(s) despite instructions", spec.raw, tool_calls)
    return CLIResult(
        text=text,
        prompt_tokens=int(usage.get("input_tokens") or 0),
        completion_tokens=int(usage.get("output_tokens") or 0) + int(usage.get("thinking_tokens") or 0),
        cost_usd=0.0,
        hidden_reasoning="",
        tool_calls=tool_calls,
        raw={"usage": usage, "status": status_str},
    )

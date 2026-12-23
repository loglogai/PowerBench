"""Thin async LLM client over an OpenAI-compatible chat endpoint (OpenRouter by default).

Provides `complete_json`, which asks for a JSON object, validates it against a pydantic
model plus an optional game-level validator, and re-prompts with the error on failure.
Every call is appended to a JSONL call log for auditing.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

from loguru import logger
from openai import APIConnectionError, APIStatusError, AsyncOpenAI, RateLimitError
from pydantic import BaseModel, ValidationError

from .providers import ModelSpec, ProviderError, ProviderFatal, ProviderRateLimited, ProviderRefused, complete_agy, complete_claude, complete_codex

T = TypeVar("T", bound=BaseModel)

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


class LLMError(RuntimeError):
    pass


class BudgetExceeded(RuntimeError):
    """API spend passed the cap; the game runner must stop rather than fall back to bots."""


@dataclass
class Usage:
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    by_model: dict[str, dict[str, float]] = field(default_factory=dict)

    def add(self, model: str, prompt: int, completion: int, cost: float) -> None:
        self.calls += 1
        self.prompt_tokens += prompt
        self.completion_tokens += completion
        self.cost_usd += cost
        m = self.by_model.setdefault(model, {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0})
        m["calls"] += 1
        m["prompt_tokens"] += prompt
        m["completion_tokens"] += completion
        m["cost_usd"] += cost

    def as_dict(self) -> dict[str, Any]:
        return {
            "calls": self.calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "cost_usd": round(self.cost_usd, 6),
            "by_model": self.by_model,
        }


def strip_thousands_separators(text: str) -> str:
    """Turn `3,000` into `3000` outside JSON strings (models write ducat amounts with a thousands comma)."""
    out: list[str] = []
    in_str = False
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1]); i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True; out.append(c)
        elif c == "," and out and out[-1].isdigit() and text[i + 1 : i + 4].isdigit() and not text[i + 4 : i + 5].isdigit():
            pass  # drop the separator
        else:
            out.append(c)
        i += 1
    return "".join(out)


def extract_json_object(text: str) -> dict[str, Any]:
    """Pull the first JSON object out of a model reply (tolerates code fences, prose and `3,000`-style numbers)."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    candidates = [fence.group(1)] if fence else []
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])
    last_err: Exception | None = None
    for cand in candidates + [strip_thousands_separators(c) for c in candidates]:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError as e:  # try the next candidate
            last_err = e
    raise ValueError(f"no JSON object found in reply ({last_err})")


class LLMClient:
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        call_log: Path | None = None,
        max_attempts: int = 4,
        request_timeout: float = 180.0,
        concurrency: int = 8,
        reasoning_effort: str | None = None,
        reasoning_max_tokens: int | None = None,
        cli_timeout: float = 900.0,
        rate_limit_max_wait: float = 6 * 3600,
        max_cost_usd: float | None = None,
    ) -> None:
        self.base_url = base_url or os.environ.get("POWERBENCH_BASE_URL") or OPENROUTER_BASE_URL
        self._is_openrouter = "openrouter.ai" in self.base_url
        if api_key is not None:
            self._api_key: str | None = api_key
        elif self._is_openrouter:
            # Never route OPENAI_API_KEY to OpenRouter's default endpoint.
            self._api_key = os.environ.get("OPENROUTER_API_KEY")
        else:
            self._api_key = os.environ.get("OPENAI_API_KEY") or os.environ.get("POWERBENCH_API_KEY")
        self._request_timeout = request_timeout
        self._client: AsyncOpenAI | None = None  # created on first API call
        self.cli_timeout = cli_timeout
        self.rate_limit_max_wait = rate_limit_max_wait
        self.max_cost_usd = max_cost_usd
        self.call_log = call_log
        self.max_attempts = max_attempts
        self.usage = Usage()
        self._sem = asyncio.Semaphore(concurrency)
        self._no_reasoning_control: set[str] = set()  # models that reject the OpenRouter `reasoning` parameter
        # OpenRouter unified reasoning control: effort low|medium|high, "none" disables hidden thinking,
        # max_tokens hard-caps it (models that only support one of the two ignore the other).
        self.reasoning_effort = reasoning_effort
        self.reasoning_max_tokens = reasoning_max_tokens

    async def complete(
        self,
        model: str,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int = 4000,
        tag: str = "",
    ) -> str:
        """One chat completion. Retries transient failures with backoff."""
        spec = ModelSpec.parse(model)
        if spec.is_cli:
            return await self._complete_cli(spec, messages, max_tokens, tag)
        if self._client is None:
            if not self._api_key:
                if self._is_openrouter:
                    raise LLMError(
                        f"OPENROUTER_API_KEY is required for OpenRouter endpoint ({self.base_url}); "
                        "set OPENROUTER_API_KEY or configure POWERBENCH_BASE_URL for another provider"
                    )
                raise LLMError(
                    f"OPENAI_API_KEY (or POWERBENCH_API_KEY) is required for endpoint ({self.base_url})"
                )
            self._client = AsyncOpenAI(
                api_key=self._api_key,
                base_url=self.base_url,
                timeout=self._request_timeout,
                max_retries=2,
                default_headers={"HTTP-Referer": "https://github.com/loglogai/PowerBench", "X-Title": "powerbench"},
            )
        model = spec.model
        kwargs: dict[str, Any] = {"model": model, "messages": messages, "max_tokens": max_tokens}
        if temperature is not None:
            kwargs["temperature"] = temperature
        extra: dict[str, Any] = {}
        if self._is_openrouter:
            extra["usage"] = {"include": True}
        reasoning: dict[str, Any] = {}
        if model in self._no_reasoning_control:
            pass
        elif self.reasoning_effort == "none":
            reasoning["enabled"] = False
        elif self.reasoning_effort:
            reasoning["effort"] = self.reasoning_effort
        if self.reasoning_max_tokens:
            reasoning["max_tokens"] = self.reasoning_max_tokens
        if reasoning:
            extra["reasoning"] = reasoning
        if extra:
            kwargs["extra_body"] = extra
        delay = 2.0
        last_exc: Exception | None = None
        for attempt in range(1, 6):
            t0 = time.time()
            try:
                async with self._sem:
                    resp = await self._client.chat.completions.create(**kwargs)
                text = (resp.choices[0].message.content or "") if resp.choices else ""
                msg_extra = (getattr(resp.choices[0].message, "model_extra", None) or {}) if resp.choices else {}
                hidden_reasoning = msg_extra.get("reasoning") or ""
                usage = resp.usage
                cost = 0.0
                p_tok = c_tok = 0
                if usage is not None:
                    p_tok = usage.prompt_tokens or 0
                    c_tok = usage.completion_tokens or 0
                    extra = getattr(usage, "model_extra", None) or {}
                    cost = float(extra.get("cost") or 0.0)
                self.usage.add(model, p_tok, c_tok, cost)
                if self.max_cost_usd is not None and self.usage.cost_usd > self.max_cost_usd:
                    raise BudgetExceeded(f"spend ${self.usage.cost_usd:.2f} exceeds cap ${self.max_cost_usd:.2f}")
                self._log(
                    {
                        "ts": time.time(),
                        "tag": tag,
                        "model": model,
                        "messages": messages,
                        "response": text,
                        "hidden_reasoning": hidden_reasoning,
                        "usage": {"prompt_tokens": p_tok, "completion_tokens": c_tok, "cost_usd": cost},
                        "latency_s": round(time.time() - t0, 3),
                        "attempt": attempt,
                    }
                )
                if not text.strip():
                    finish = resp.choices[0].finish_reason if resp.choices else None
                    if finish == "length" and kwargs["max_tokens"] < 32000:
                        kwargs["max_tokens"] *= 2  # reasoning ate the budget; give the next attempt more room
                    raise LLMError(f"empty completion from {model} (finish_reason={finish})")
                return text
            except (RateLimitError, APIConnectionError) as e:
                last_exc = e
                logger.warning("{} transient error (attempt {}): {}", model, attempt, e)
            except APIStatusError as e:
                last_exc = e
                if e.status_code >= 500:
                    logger.warning("{} server error (attempt {}): {}", model, attempt, e)
                elif e.status_code == 400 and "reasoning" in str(e).lower() and "extra_body" in kwargs and "reasoning" in kwargs["extra_body"]:
                    # If disabling reasoning is rejected ("mandatory for this endpoint"), step down to minimal/low effort first.
                    cur_r = kwargs["extra_body"]["reasoning"]
                    if cur_r.get("enabled") is False:
                        logger.warning("{} rejects disabling reasoning ({}); retrying with effort='low'", model, str(e)[:120])
                        kwargs["extra_body"]["reasoning"] = {"effort": "low"}
                        continue
                    logger.warning("{} rejects the reasoning parameter ({}); retrying without it", model, str(e)[:120])
                    self._no_reasoning_control.add(model)
                    del kwargs["extra_body"]["reasoning"]
                    continue
                else:
                    raise LLMError(f"{model}: {e}") from e
            except LLMError as e:
                last_exc = e
                logger.warning("{} (attempt {}): {}", model, attempt, e)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)
        raise LLMError(f"{model}: giving up after retries: {last_exc}")

    async def _complete_cli(self, spec: ModelSpec, messages: list[dict[str, str]], max_tokens: int, tag: str) -> str:
        delay = 5.0
        last_exc: Exception | None = None
        for attempt in range(1, 8):
            t0 = time.time()
            try:
                async with self._sem:
                    if spec.provider == "claude":
                        res = await complete_claude(spec, messages, self.reasoning_effort, self.cli_timeout, max_tokens)
                    elif spec.provider == "codex":
                        res = await complete_codex(spec, messages, self.reasoning_effort, self.cli_timeout)
                    elif spec.provider == "agy":
                        res = await complete_agy(spec, messages, self.reasoning_effort, self.cli_timeout)
                    else:
                        raise ProviderFatal(f"unsupported CLI provider: {spec.provider}")
                self.usage.add(spec.raw, res.prompt_tokens, res.completion_tokens, res.cost_usd)
                self._log(
                    {
                        "ts": time.time(),
                        "tag": tag,
                        "model": spec.raw,
                        "messages": messages,
                        "response": res.text,
                        "hidden_reasoning": res.hidden_reasoning,
                        "usage": {"prompt_tokens": res.prompt_tokens, "completion_tokens": res.completion_tokens, "cost_usd": res.cost_usd},
                        "tool_calls": res.tool_calls,
                        "provider_raw": res.raw,
                        "latency_s": round(time.time() - t0, 3),
                        "attempt": attempt,
                    }
                )
                if not res.text.strip():
                    raise LLMError(f"empty completion from {spec.raw}")
                return res.text
            except ProviderRateLimited as e:
                # wait for provider rate-limit reset rather than falling back to a bot
                wait = (e.resume_at - time.time() + 60) if e.resume_at else 900.0
                wait = min(max(wait, 60.0), self.rate_limit_max_wait)
                self._log({"ts": time.time(), "tag": tag, "model": spec.raw, "messages": messages, "response": "", "error": str(e)[:1000], "latency_s": round(time.time() - t0, 3), "attempt": attempt, "waiting_s": wait})
                logger.warning("{} rate-limited: {} -> waiting {:.0f} min before retrying", spec.raw, str(e)[-80:], wait / 60)
                await asyncio.sleep(wait)
                continue
            except ProviderRefused as e:
                self._log({"ts": time.time(), "tag": tag, "model": spec.raw, "messages": messages, "response": "", "error": str(e)[:1000], "latency_s": round(time.time() - t0, 3), "attempt": attempt})
                if attempt >= 2:
                    raise LLMError(f"{spec.raw}: {e}") from e
                logger.warning("{} refused by safeguards; retrying once", spec.raw)
                await asyncio.sleep(5)
                continue
            except ProviderFatal as e:
                self._log({"ts": time.time(), "tag": tag, "model": spec.raw, "messages": messages, "response": "", "error": str(e)[:1000], "latency_s": round(time.time() - t0, 3), "attempt": attempt})
                raise LLMError(f"{spec.raw}: {e}") from e
            except (ProviderError, LLMError) as e:
                last_exc = e
                self._log({"ts": time.time(), "tag": tag, "model": spec.raw, "messages": messages, "response": "", "error": str(e)[:1000], "latency_s": round(time.time() - t0, 3), "attempt": attempt})
                logger.warning("{} (attempt {}): {}", spec.raw, attempt, str(e)[:300])
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)
        raise LLMError(f"{spec.raw}: giving up after retries: {last_exc}")

    async def complete_json(
        self,
        model: str,
        system: str,
        user: str,
        schema: type[T],
        validate: Callable[[T], str | None] | None = None,
        temperature: float | None = None,
        max_tokens: int = 4000,
        tag: str = "",
    ) -> T:
        """Ask for a JSON object, validate, re-prompt on error up to `max_attempts`."""
        messages: list[dict[str, str]] = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        last_error = ""
        for attempt in range(1, self.max_attempts + 1):
            text = await self.complete(model, messages, temperature=temperature, max_tokens=max_tokens, tag=tag)
            try:
                obj = extract_json_object(text)
                parsed = schema.model_validate(obj)
                err = validate(parsed) if validate else None
                if err is None:
                    return parsed
                last_error = f"Illegal action: {err}"
            except (ValueError, ValidationError) as e:
                last_error = f"Invalid response: {e}"
            logger.info("{} invalid output (attempt {}): {}", model, attempt, last_error[:300])
            messages.append({"role": "assistant", "content": text})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"{last_error}\n\nReply again with ONLY a single valid JSON object that fixes this. "
                        "Do not add commentary outside the JSON."
                    ),
                }
            )
        raise LLMError(f"{model}: no valid {schema.__name__} after {self.max_attempts} attempts: {last_error}")

    def _log(self, record: dict[str, Any]) -> None:
        if self.call_log is None:
            return
        self.call_log.parent.mkdir(parents=True, exist_ok=True)
        with self.call_log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

"""The one place the app talks to an LLM.

Callers use `get_llm().complete_json(system=..., user=..., schema=SomePydanticModel,
cache_key=...)` and get back a validated Pydantic object. Swapping provider means adding
another class with the same method and a branch in `get_llm` (setting: LLM_PROVIDER).

GroqClient handles: JSON mode + Pydantic validation (re-asks on invalid JSON), request
spacing (requests/minute), pausing when Groq's rate-limit headers say tokens are low,
backoff on 429, an on-disk cache per cache_key, and token counts per run.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Generic, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from desk.config import Settings, get_settings

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    pass


class LLMRateLimited(LLMError):
    """Provider asked us to wait longer than llm_max_wait_s (e.g. daily token cap)."""


@dataclass
class LLMResult(Generic[T]):
    data: T
    tokens_in: int
    tokens_out: int
    cached: bool


@dataclass
class Usage:
    calls: int = 0
    cache_hits: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    json_retries: int = 0
    rate_limit_waits: int = 0
    per_call: list[dict[str, Any]] = field(default_factory=list)


class LLMClient(Protocol):
    usage: Usage

    def complete_json(
        self, *, system: str, user: str, schema: type[T], cache_key: str | None = None
    ) -> LLMResult[T]: ...


def _schema_prompt(schema: type[BaseModel]) -> str:
    return (
        "Reply with one JSON object only, no prose, matching this JSON Schema:\n"
        + json.dumps(schema.model_json_schema(), separators=(",", ":"))
    )


_DURATION = re.compile(r"(?:(\d+(?:\.\d+)?)h)?(?:(\d+(?:\.\d+)?)m(?!s))?(?:(\d+(?:\.\d+)?)s)?"
                       r"(?:(\d+(?:\.\d+)?)ms)?")


def parse_duration(value: str | None) -> float | None:
    """Groq reset headers look like '7.66s', '2m59.56s', '1h2m3s' or '120ms'."""
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        pass
    m = _DURATION.fullmatch(value.strip())
    if not m or not any(m.groups()):
        return None
    h, mi, s, ms = (float(g) if g else 0.0 for g in m.groups())
    return h * 3600 + mi * 60 + s + ms / 1000


class GroqClient:
    def __init__(
        self,
        settings: Settings,
        sdk: Any | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._s = settings
        self._sleep = sleep
        self._clock = clock
        self._next_at = 0.0
        self._pause_until = 0.0
        self.usage = Usage()
        if sdk is None:
            import groq

            if settings.groq_api_key is None:
                raise LLMError("GROQ_API_KEY is not set")
            # max_retries=0: we do our own 429 handling so waits are logged and bounded.
            sdk = groq.Groq(api_key=settings.groq_api_key.get_secret_value(), max_retries=0,
                            timeout=settings.http_timeout_s * 3)
        self._sdk: Any = sdk  # Any: tests inject a fake with the same shape

    # --- public -----------------------------------------------------------------------

    def complete_json(
        self, *, system: str, user: str, schema: type[T], cache_key: str | None = None
    ) -> LLMResult[T]:
        cpath = self._cache_path(cache_key, system, user, schema) if cache_key else None
        if cpath and cpath.exists():
            try:
                data = schema.model_validate_json(cpath.read_text(encoding="utf-8"))
            except ValidationError:
                log.warning("stale cache entry %s (schema changed); calling LLM", cpath.name)
            else:
                self.usage.cache_hits += 1
                return LLMResult(data, 0, 0, cached=True)

        messages: list[dict[str, str]] = [
            {"role": "system", "content": system + "\n\n" + _schema_prompt(schema)},
            {"role": "user", "content": user},
        ]
        tin = tout = 0
        for attempt in range(self._s.llm_max_json_retries + 1):
            content, i, o = self._call(messages)
            tin, tout = tin + i, tout + o
            try:
                data = schema.model_validate_json(content)
            except ValidationError as e:
                self.usage.json_retries += 1
                log.warning("invalid JSON from LLM (attempt %d): %s", attempt + 1,
                            str(e).splitlines()[0])
                messages += [
                    {"role": "assistant", "content": content},
                    {"role": "user", "content": "That reply was invalid: "
                     f"{e.errors(include_url=False)[:3]}. Reply again with valid JSON only."},
                ]
                continue
            if cpath:
                cpath.parent.mkdir(parents=True, exist_ok=True)
                cpath.write_text(data.model_dump_json(), encoding="utf-8")
            self.usage.per_call.append({"cache_key": cache_key, "tokens_in": tin,
                                        "tokens_out": tout})
            return LLMResult(data, tin, tout, cached=False)
        raise LLMError(f"no valid JSON after {self._s.llm_max_json_retries + 1} attempts "
                       f"(cache_key={cache_key})")

    # --- internals --------------------------------------------------------------------

    def _cache_path(self, key: str, system: str, user: str, schema: type[BaseModel]) -> Path:
        # Prompt text and schema are part of the hash: change the prompt and old answers
        # are not reused by mistake.
        h = hashlib.sha256(
            "\x00".join([self._s.llm_model, system, user,
                         json.dumps(schema.model_json_schema(), sort_keys=True)]).encode()
        ).hexdigest()[:16]
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", key)
        return self._s.data_dir / "llm_cache" / f"{safe}-{h}.json"

    def _throttle(self) -> None:
        now = self._clock()
        wait = max(self._next_at - now, self._pause_until - now, 0.0)
        if wait > 0:
            log.info("LLM throttle: waiting %.1fs", wait)
            self._sleep(wait)
        self._next_at = max(now, self._next_at) + 60.0 / self._s.llm_requests_per_minute

    def _call(self, messages: list[dict[str, str]]) -> tuple[str, int, int]:
        import groq

        # Rough token estimate: ~4 characters per token, plus a typical reply (~1k tokens).
        est = sum(len(m["content"]) for m in messages) // 4 + 1024
        for attempt in range(self._s.llm_max_rate_limit_retries + 1):
            self._throttle()
            try:
                raw = self._sdk.chat.completions.with_raw_response.create(
                    model=self._s.llm_model,
                    messages=messages,
                    response_format={"type": "json_object"},
                    temperature=0,
                    reasoning_effort=self._s.llm_reasoning_effort,
                    max_completion_tokens=self._s.llm_max_output_tokens,
                )
            except groq.RateLimitError as e:
                wait = (parse_duration(e.response.headers.get("retry-after"))
                        or 2.0 * 2 ** attempt)
                if wait > self._s.llm_max_wait_s:
                    raise LLMRateLimited(f"Groq asks to wait {wait:.0f}s; stopping. "
                                         "Re-run later: finished calls are cached.") from e
                self.usage.rate_limit_waits += 1
                log.warning("Groq 429; waiting %.1fs (retry %d)", wait, attempt + 1)
                self._sleep(wait)
                continue
            self._read_limits(raw.headers, est)
            resp = raw.parse()
            u = resp.usage
            i, o = (u.prompt_tokens, u.completion_tokens) if u else (0, 0)
            self.usage.calls += 1
            self.usage.tokens_in += i
            self.usage.tokens_out += o
            log.info("LLM call: %d in / %d out tokens", i, o)
            return resp.choices[0].message.content or "", i, o
        raise LLMRateLimited("still rate-limited after retries")

    def _read_limits(self, headers: Any, est_tokens: int) -> None:
        """If the next call would exceed what's left this window, pause until reset."""
        def num(name: str) -> int | None:
            v = headers.get(name)
            return int(v) if v and v.isdigit() else None

        left_req = num("x-ratelimit-remaining-requests")
        left_tok = num("x-ratelimit-remaining-tokens")
        pause = 0.0
        if left_req == 0:
            pause = parse_duration(headers.get("x-ratelimit-reset-requests")) or 0.0
        if left_tok is not None and left_tok < est_tokens:
            pause = max(pause, parse_duration(headers.get("x-ratelimit-reset-tokens")) or 0.0)
        if pause:
            log.info("Groq limits low (requests=%s, tokens=%s); pausing %.1fs before next call",
                     left_req, left_tok, pause)
            self._pause_until = self._clock() + pause


def get_llm(settings: Settings | None = None) -> LLMClient:
    s = settings or get_settings()
    if s.llm_provider == "groq":
        return GroqClient(s)
    raise LLMError(f"unknown LLM provider {s.llm_provider!r}")


if __name__ == "__main__":
    # Smoke test: one tiny real call to the configured provider.
    from desk.log import setup_logging

    class Ping(BaseModel):
        answer: str

    setup_logging()
    llm = get_llm()
    r = llm.complete_json(system="You are a test.", user='Return {"answer": "pong"}.',
                          schema=Ping)
    print(r.data, f"tokens in/out: {r.tokens_in}/{r.tokens_out}")

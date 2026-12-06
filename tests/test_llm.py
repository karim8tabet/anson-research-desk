from types import SimpleNamespace
from typing import Any

import groq
import httpx
import pytest
from pydantic import BaseModel

from desk.config import Settings
from desk.llm import GroqClient, LLMError, LLMRateLimited, parse_duration


class Answer(BaseModel):
    answer: str


def rate_limit(retry_after: str) -> groq.RateLimitError:
    resp = httpx.Response(429, headers={"retry-after": retry_after},
                          request=httpx.Request("POST", "https://api.groq.com/x"))
    return groq.RateLimitError("rate limited", response=resp, body=None)


class FakeSDK:
    """Mimics sdk.chat.completions.with_raw_response.create(...)."""

    def __init__(self, replies: list[str | Exception], headers: dict[str, str] | None = None):
        self.replies = replies
        self.headers = headers or {}
        self.calls: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(
            with_raw_response=SimpleNamespace(create=self._create)))

    def _create(self, **kw: Any) -> Any:
        self.calls.append(kw)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        resp = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=r))],
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5))
        return SimpleNamespace(headers=self.headers, parse=lambda: resp)


def client(settings: Settings, sdk: FakeSDK) -> tuple[GroqClient, list[float]]:
    slept: list[float] = []
    t = [0.0]

    def sleep(s: float) -> None:
        slept.append(s)
        t[0] += s

    return GroqClient(settings, sdk=sdk, sleep=sleep, clock=lambda: t[0]), slept


def test_valid_json_is_parsed_and_tokens_counted(settings: Settings) -> None:
    sdk = FakeSDK(['{"answer": "pong"}'])
    c, _ = client(settings, sdk)
    r = c.complete_json(system="s", user="u", schema=Answer)
    assert r.data.answer == "pong"
    assert (r.tokens_in, r.tokens_out, r.cached) == (10, 5, False)
    assert sdk.calls[0]["model"] == "openai/gpt-oss-120b"
    assert sdk.calls[0]["response_format"] == {"type": "json_object"}


def test_invalid_json_is_retried_with_error_feedback(settings: Settings) -> None:
    sdk = FakeSDK(['{"wrong": 1}', '{"answer": "ok"}'])
    c, _ = client(settings, sdk)
    r = c.complete_json(system="s", user="u", schema=Answer)
    assert r.data.answer == "ok"
    assert r.tokens_in == 20
    assert c.usage.json_retries == 1
    assert "invalid" in sdk.calls[1]["messages"][-1]["content"]


def test_gives_up_after_json_retries(settings: Settings) -> None:
    c, _ = client(settings, FakeSDK(["nope"] * 3))
    with pytest.raises(LLMError, match="no valid JSON"):
        c.complete_json(system="s", user="u", schema=Answer)


def test_cache_hit_makes_no_call(settings: Settings) -> None:
    sdk = FakeSDK(['{"answer": "a"}'])
    c, _ = client(settings, sdk)
    c.complete_json(system="s", user="u", schema=Answer, cache_key="0001-23")
    r = c.complete_json(system="s", user="u", schema=Answer, cache_key="0001-23")
    assert r.cached and r.data.answer == "a"
    assert len(sdk.calls) == 1
    assert c.usage.cache_hits == 1


def test_changed_prompt_is_not_served_from_cache(settings: Settings) -> None:
    sdk = FakeSDK(['{"answer": "a"}', '{"answer": "b"}'])
    c, _ = client(settings, sdk)
    c.complete_json(system="s", user="u", schema=Answer, cache_key="k")
    r = c.complete_json(system="s v2", user="u", schema=Answer, cache_key="k")
    assert r.data.answer == "b"


def test_429_backs_off_then_succeeds(settings: Settings) -> None:
    c, slept = client(settings, FakeSDK([rate_limit("4"), '{"answer": "ok"}']))
    assert c.complete_json(system="s", user="u", schema=Answer).data.answer == "ok"
    assert 4.0 in slept
    assert c.usage.rate_limit_waits == 1


def test_long_429_stops_the_run(settings: Settings) -> None:
    c, _ = client(settings, FakeSDK([rate_limit("3600")]))
    with pytest.raises(LLMRateLimited):
        c.complete_json(system="s", user="u", schema=Answer)


def test_requests_are_spaced_by_rpm(settings: Settings) -> None:
    c, slept = client(settings, FakeSDK(['{"answer": "1"}', '{"answer": "2"}']))
    c.complete_json(system="s", user="u", schema=Answer)
    c.complete_json(system="s", user="u2", schema=Answer)
    assert slept == [pytest.approx(60 / settings.llm_requests_per_minute)]


def test_low_token_headers_pause_next_call(settings: Settings) -> None:
    sdk = FakeSDK(['{"answer": "1"}', '{"answer": "2"}'],
                  headers={"x-ratelimit-remaining-tokens": "10",
                           "x-ratelimit-reset-tokens": "7.5s"})
    c, slept = client(settings, sdk)
    c.complete_json(system="s", user="u", schema=Answer)
    c.complete_json(system="s", user="u2", schema=Answer)
    assert slept == [pytest.approx(7.5)]


@pytest.mark.parametrize("raw,expected", [
    ("7.66s", 7.66), ("2m59.56s", 179.56), ("1h2m3s", 3723.0), ("120ms", 0.12),
    ("5", 5.0), ("", None), (None, None), ("soon", None),
])
def test_parse_duration(raw: str | None, expected: float | None) -> None:
    assert parse_duration(raw) == (pytest.approx(expected) if expected else expected)

import os
import time
from pathlib import Path

import httpx
import pytest

from desk.config import Settings
from desk.sec.client import RateLimiter, SecClient, SecError, cache_path

SUB_URL = "https://data.sec.gov/submissions/CIK0001491072.json"
ARCH_URL = "https://www.sec.gov/Archives/edgar/data/1491072/000119312526460605/index.json"


class FakeClock:
    def __init__(self) -> None:
        self.t = 100.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.slept.append(s)
        self.t += s


def make_client(settings: Settings, responses: list[httpx.Response | Exception]):
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    slept: list[float] = []
    c = SecClient(settings, limiter=RateLimiter(1000), transport=httpx.MockTransport(handler),
                  sleep=slept.append)
    return c, seen, slept


def test_rate_limiter_spaces_calls() -> None:
    clock = FakeClock()
    lim = RateLimiter(4, clock=clock, sleep=clock.sleep)
    for _ in range(3):
        lim.acquire()
    assert clock.slept == pytest.approx([0.25, 0.25])


def test_rate_limiter_no_wait_when_calls_are_slow() -> None:
    clock = FakeClock()
    lim = RateLimiter(4, clock=clock, sleep=clock.sleep)
    lim.acquire()
    clock.t += 1
    lim.acquire()
    assert clock.slept == []


def test_sends_user_agent(settings: Settings) -> None:
    c, seen, _ = make_client(settings, [httpx.Response(200, json={"ok": 1})])
    assert c.get_json(SUB_URL) == {"ok": 1}
    assert seen[0].headers["User-Agent"] == "Test User test@example.com"


def test_second_call_hits_cache(settings: Settings) -> None:
    c, seen, _ = make_client(settings, [httpx.Response(200, content=b"x")])
    assert c.get_bytes(SUB_URL) == b"x"
    assert c.get_bytes(SUB_URL) == b"x"
    assert len(seen) == 1
    assert c.stats == {"network": 1, "cache_hits": 1, "errors": 0}
    assert cache_path(settings.cache_dir, SUB_URL).read_bytes() == b"x"


def _age(path: Path, hours: float) -> None:
    old = time.time() - hours * 3600
    os.utime(path, (old, old))


def test_index_files_expire_but_archives_do_not(settings: Settings) -> None:
    c, seen, _ = make_client(settings, [httpx.Response(200, content=b"a"),
                                        httpx.Response(200, content=b"b"),
                                        httpx.Response(200, content=b"new")])
    c.get_bytes(SUB_URL)
    c.get_bytes(ARCH_URL)
    _age(cache_path(settings.cache_dir, SUB_URL), settings.index_cache_ttl_hours + 1)
    _age(cache_path(settings.cache_dir, ARCH_URL), 24 * 365)
    assert c.get_bytes(SUB_URL) == b"new"  # refetched
    assert c.get_bytes(ARCH_URL) == b"b"  # still cached
    assert len(seen) == 3


def test_retries_429_honouring_retry_after(settings: Settings) -> None:
    c, seen, slept = make_client(settings, [
        httpx.Response(429, headers={"Retry-After": "3"}),
        httpx.Response(503),
        httpx.Response(200, content=b"ok"),
    ])
    assert c.get_bytes(SUB_URL) == b"ok"
    assert slept == [3.0, 2.0]  # Retry-After, then backoff base*2^1
    assert len(seen) == 3


def test_retries_transport_errors(settings: Settings) -> None:
    c, _, slept = make_client(settings, [httpx.ConnectTimeout("t"),
                                         httpx.Response(200, content=b"ok")])
    assert c.get_bytes(SUB_URL) == b"ok"
    assert slept == [1.0]


def test_403_is_not_retried(settings: Settings) -> None:
    c, seen, _ = make_client(settings, [httpx.Response(403)])
    with pytest.raises(SecError, match="403"):
        c.get_bytes(SUB_URL)
    assert len(seen) == 1
    assert not cache_path(settings.cache_dir, SUB_URL).exists()


def test_gives_up_after_max_retries(settings: Settings) -> None:
    c, seen, slept = make_client(settings, [httpx.Response(500)] * 4)
    with pytest.raises(SecError, match="gave up after 4"):
        c.get_bytes(SUB_URL)
    assert len(seen) == 4
    assert slept == [1.0, 2.0, 4.0]
    assert c.stats["errors"] == 1

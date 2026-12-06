"""SEC EDGAR HTTP client: User-Agent from env, shared rate limit, retries, disk cache.

Cache rule: anything under /Archives/ is immutable once filed, so it is cached forever.
Index-style files (submissions JSON, company_tickers.json) change daily, so they expire
after `index_cache_ttl_hours`.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from desk.config import Settings

log = logging.getLogger(__name__)

RETRY_STATUSES = {429, 500, 502, 503, 504}


class SecError(RuntimeError):
    """A request to SEC failed for good (after retries, or a non-retryable status)."""


class RateLimiter:
    """Spaces calls at least 1/rate seconds apart. Thread-safe, so one instance can be shared."""

    def __init__(
        self,
        rate_per_s: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._interval = 1.0 / rate_per_s
        self._clock = clock
        self._sleep = sleep
        self._next_at = 0.0
        self._lock = threading.Lock()

    def acquire(self) -> None:
        with self._lock:
            now = self._clock()
            wait = self._next_at - now
            if wait > 0:
                self._sleep(wait)
                now = self._next_at
            self._next_at = now + self._interval


def cache_path(cache_dir: Path, url: str) -> Path:
    """data/cache/<host>/<path>. Mirrors EDGAR's layout, so files are easy to find by hand."""
    parts = urlsplit(url)
    path = parts.path.lstrip("/") or "index"
    if parts.query:
        raise ValueError(f"query strings are not cached: {url}")
    return cache_dir / parts.netloc / path


def is_immutable(url: str) -> bool:
    return "/Archives/edgar/data/" in urlsplit(url).path


class SecClient:
    def __init__(
        self,
        settings: Settings,
        limiter: RateLimiter | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._s = settings
        self._limiter = limiter or RateLimiter(settings.sec_max_rps)
        self._sleep = sleep
        self._http = httpx.Client(
            headers={
                "User-Agent": settings.sec_user_agent.get_secret_value(),
                "Accept-Encoding": "gzip, deflate",
            },
            timeout=settings.http_timeout_s,
            transport=transport,
            follow_redirects=True,
        )
        self.stats = {"network": 0, "cache_hits": 0, "errors": 0}

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> SecClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # --- public API -------------------------------------------------------------------

    def get_bytes(self, url: str) -> bytes:
        path = cache_path(self._s.cache_dir, url)
        if self._is_fresh(path, url):
            self.stats["cache_hits"] += 1
            log.debug("cache hit %s", url)
            return path.read_bytes()
        body = self._fetch(url)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(body)
        tmp.replace(path)  # atomic: a crash never leaves a half-written cache file
        return body

    def get_json(self, url: str) -> Any:
        return json.loads(self.get_bytes(url))

    def get_text(self, url: str) -> str:
        return self.get_bytes(url).decode("utf-8", errors="replace")

    def submissions(self, cik: int) -> Any:
        return self.get_json(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")

    # --- internals --------------------------------------------------------------------

    def _is_fresh(self, path: Path, url: str) -> bool:
        if not path.exists():
            return False
        if is_immutable(url):
            return True
        age_h = (time.time() - path.stat().st_mtime) / 3600
        return age_h < self._s.index_cache_ttl_hours

    def _fetch(self, url: str) -> bytes:
        attempts = self._s.http_max_retries + 1
        for attempt in range(1, attempts + 1):
            self._limiter.acquire()
            t0 = time.monotonic()
            try:
                resp = self._http.get(url)
            except httpx.TransportError as e:  # timeouts, DNS, connection resets
                status, retry_after, reason = None, None, type(e).__name__
            else:
                ms = (time.monotonic() - t0) * 1000
                log.info("GET %s -> %s (%.0f ms)", url, resp.status_code, ms)
                self.stats["network"] += 1
                if resp.status_code == 200:
                    return resp.content
                status, reason = resp.status_code, f"HTTP {resp.status_code}"
                retry_after = _retry_after(resp)
                if status not in RETRY_STATUSES:
                    # 403 from SEC usually means a missing/bad User-Agent or a block.
                    self.stats["errors"] += 1
                    raise SecError(f"{reason} for {url}")
            if attempt == attempts:
                break
            delay = retry_after or self._s.http_backoff_base_s * 2 ** (attempt - 1)
            log.warning("%s for %s; retry %d/%d in %.1fs", reason, url, attempt,
                        attempts - 1, delay)
            self._sleep(delay)
        self.stats["errors"] += 1
        raise SecError(f"gave up after {attempts} attempts ({reason}) for {url}")


def _retry_after(resp: httpx.Response) -> float | None:
    value = resp.headers.get("Retry-After")
    try:
        return float(value) if value else None
    except ValueError:
        return None  # HTTP-date form; fall back to exponential backoff


if __name__ == "__main__":
    # Acceptance check for M1: fetch Anson's submissions JSON twice; 2nd read hits the cache.
    from desk.config import get_settings
    from desk.log import setup_logging

    setup_logging()
    s = get_settings()
    with SecClient(s) as c:
        data = c.submissions(s.anson_cik)
        recent = data["filings"]["recent"]
        print(f"CIK {data['cik']}: {data['name']} - {len(recent['form'])} recent filings")
        print(f"cached at {cache_path(s.cache_dir, f'https://data.sec.gov/submissions/CIK{s.anson_cik:010d}.json')}")
        c.submissions(s.anson_cik)
        print(f"stats after 2 calls: {c.stats}")

# Architecture

Status: **M1 (scaffold)** done. Later milestones add sections here.

```
.env ──> desk/config.py (Settings: secrets + scope knobs, validated at startup)
             │
             ├──> desk/sec/client.py  SecClient ──> SEC EDGAR (data.sec.gov, www.sec.gov)
             │       RateLimiter (8 req/s, shared, thread-safe)
             │       retry: 429/5xx/network errors, Retry-After or 1s,2s,4s backoff
             │       disk cache data/cache/<host>/<path>
             │         /Archives/...  cached forever (filings never change)
             │         other files    6 h TTL (submissions JSON updates daily)
             │
             └──> desk/llm.py  get_llm() -> LLMClient (protocol)
                     GroqClient (openai/gpt-oss-120b)
                       JSON mode -> Pydantic validate -> re-ask on invalid (max 2)
                       throttle: requests/min spacing + pause when rate-limit headers run low
                       429: wait Retry-After; if > 120 s stop run (daily cap), rerun resumes
                       cache data/llm_cache/<key>-<hash(model,prompt,schema)>.json
                       Usage: calls, tokens in/out, retries (written to `runs` in M4)
```

## Modules
| File | Role |
|---|---|
| `desk/config.py` | pydantic-settings `Settings`; secrets as `SecretStr` so they never print |
| `desk/log.py` | logging format; silences httpx request logs |
| `desk/sec/client.py` | the only code that talks to SEC |
| `desk/llm.py` | the only code that talks to an LLM |

## Checks
- `python -m desk.sec.client`: fetches Anson's submissions JSON, then reads it again from cache
- `python -m desk.llm`: one tiny real LLM call
- CI (`.github/workflows/ci.yml`): ruff, mypy, pytest on every PR; no network or secrets needed

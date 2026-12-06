# Decisions

One line per choice: what, and why.

## M1 – scaffold (2026-12-06)
- CIK 1491072 verified live: "Anson Funds Management LP" (formerly Frigate Ventures LP).
- Groq `openai/gpt-oss-120b` instead of the Claude API (user change); all calls go through `desk/llm.py` so the provider is one setting (`LLM_PROVIDER`).
- JSON mode + Pydantic validation + re-ask with the error, not strict `json_schema` mode: works with any provider; strict mode needs every field required.
- Own 429 handling (SDK `max_retries=0`): waits are logged and capped; a wait over 120 s (daily token cap) stops the run instead of hanging; cache lets the rerun resume.
- LLM cache key includes a hash of model + prompt + schema: editing a prompt can't silently reuse stale answers.
- SEC limiter is simple request spacing (8/s), not a token bucket: never bursts, easier to reason about, under SEC's 10/s.
- Cache by URL path mirroring EDGAR; `/Archives/` forever, everything else 6 h TTL: filings are immutable but the submissions list is not.
- Hand-written retry loop instead of tenacity: ~15 lines, one less dependency, easy to test with an injected `sleep`.
- 403 is not retried: from SEC it means a bad User-Agent or a block, retrying makes it worse.
- `httpx.MockTransport` for tests instead of respx: built in, no extra dependency.
- Settings fail fast if `SEC_USER_AGENT` lacks a name and email (SEC requirement).
- Dependencies added per milestone, not up front (SQLAlchemy/RapidFuzz arrive in M2).

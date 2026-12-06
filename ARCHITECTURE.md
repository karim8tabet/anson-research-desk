# Architecture

Status: **M1 (scaffold), M2 (holdings), M3 (filings)** done. Later milestones add sections here.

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

## M2 holdings pipeline (`python -m desk.pipeline.run --stage holdings`)
```
Anson submissions JSON ─> latest 13F-HR (13F-HR/A for same period: logged, not merged)
  └─> filing index.json ─> the one non-primary .xml = info table
        └─> parse rows (namespace-agnostic) ─> keep equity: no putCall, SH, class in {Equity, ADR}
              └─> sum by CUSIP ─> rank by value ─> top 15
                    └─> CompanyMatcher(company_tickers.json) ─> companies + holdings (SQLite)
```
Matching: normalize names (uppercase, drop INC/CORP/CO/LTD/...); a unique exact normalized match is
accepted; otherwise RapidFuzz `token_sort_ratio` >= 92 and no other CIK within 3 points.
Anything else: `cik=NULL, needs_review=True` plus a reason, printed as the review list.

Tables: `companies(cusip PK, name, cik, ticker, matched_title, match_score, needs_review, review_reason)`,
`holdings(report_date+cusip PK, accession, value_usd, shares, rank)`. Re-running replaces that period's rows.

## M3 filings pipeline (`python -m desk.pipeline.run --stage filings`)
```
latest holdings (companies with a confirmed CIK; unmatched ones skipped and listed)
  └─> company submissions JSON ─> 8-Ks and 6-Ks filed in the last 90 days (form set is configurable)
        └─> for each new accession (already-saved ones are skipped):
              primary 8-K document ──────────────> data/text/<cik>/<accession>/primary.txt
              <accession>-index.html ─> row typed EX-99.1 (press release) ─> .../ex99_1.txt
              row in `filings` (raw HTML stays in data/cache, path stored in raw_path)
```
A failed download is logged and listed in the run summary; the run continues with the next filing.
Text: BeautifulSoup, scripts/styles and the hidden inline-XBRL header removed, whitespace tidied.

## Modules
| File | Role |
|---|---|
| `desk/config.py` | pydantic-settings `Settings`; secrets as `SecretStr` so they never print |
| `desk/log.py` | logging format; silences httpx request logs |
| `desk/sec/client.py` | the only code that talks to SEC |
| `desk/llm.py` | the only code that talks to an LLM |
| `desk/db.py` | SQLAlchemy models + engine (data/desk.sqlite) |
| `desk/sec/parse.py` | pure parsers: submissions rows, 13F info table |
| `desk/pipeline/match.py` | 13F name -> CIK matcher |
| `desk/pipeline/holdings.py` | M2 stage |
| `desk/pipeline/filings.py` | M3 stage |
| `desk/pipeline/run.py` | CLI entry point for stages |

## Checks
- `python -m desk.sec.client`: fetches Anson's submissions JSON, then reads it again from cache
- `python -m desk.llm`: one tiny real LLM call
- CI (`.github/workflows/ci.yml`): ruff, mypy, pytest on every PR; no network or secrets needed

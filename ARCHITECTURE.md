# Architecture

Status: **M1–M5, M7–M12** done. M6 (accuracy against hand labels) waits for labels; `eval/run.py` reports everything that can be measured without them.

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

## M4 analyze (`python -m desk.pipeline.run --stage analyze`)
```
each filing without an event row
  ├─ rules: 8-K item codes -> rule_label + rule_type (most specific item wins; 6-K -> Other)
  ├─ prompt: item-code hints + filing text from first "Item x.xx" to SIGNATURE (6,000 chars)
  │          + press release (first 8,000 chars)
  ├─ ONE LLM call (llm.py, cached per accession + prompt version) returns FilingAnalysis:
  │     event_type (7 types), summary, fields[name, value, quote], tone, tone_reason, tone_quote
  └─ verify.py (no AI): each quote vs the FULL filing text
        normalize (case, curly quotes, dashes, whitespace) -> exact substring = 100,
        else RapidFuzz partial_ratio; a quote with "..." is split and every piece checked
        verified = score >= 90 AND every number in value appears in the quote
  -> events (one per filing; verified = all its fields verified), fields, runs (tokens, cost)
```
If Groq asks to wait > 2 min (daily cap), the run stops, records why in `runs.errors`, and the
next run continues from the first filing without an event.

## M5 sentiment (`python -m desk.pipeline.run --stage sentiment`)
```
each analyzed filing without a sentiment row
  text = press release (EX-99.1), else the 8-K body (Item ... to SIGNATURE)
  └─> split_sentences: join broken lines, keep prose (>= 40 chars, >= 6 words, mostly letters),
      drop legal boilerplate (forward-looking statements, safe harbor...), max 150
        └─> FinBERT (ProsusAI/finbert, local CPU) -> P(positive), P(negative), P(neutral) per sentence
              score = mean(P(pos) - P(neg))  in [-1, 1];  label: > 0.1 positive, < -0.1 negative
              disagrees = FinBERT label != LLM tone (from M4)  -> `sentiment` table
```
FinBERT is loaded once per run (~440 MB, cached by Hugging Face after the first download).

## Full run (`python -m desk.pipeline.run --stage all`, or POST /pipeline/run)
holdings -> filings -> analyze -> sentiment. Every stage skips work already done, so a rerun with
nothing new makes no LLM calls (verified live: 0 processed, seconds).

## M7 API (`uvicorn desk.api.main:app`, interactive docs at http://localhost:8000/docs)
| Endpoint | Returns |
|---|---|
| `GET /holdings` | latest 13F top holdings, each with event count, unverified-field count, newest event + sentiment |
| `GET /events?type=&cik=&since=&limit=` | event feed, newest first, with fields and quotes |
| `GET /companies/{cik}` | one company: holding + full event timeline (404 if not a holding) |
| `GET /runs` | recent pipeline runs: filings processed, tokens, cost, errors |
| `POST /pipeline/run` | starts a full run in a background thread; 202, or 409 if one is running |
| `GET /pipeline/status` | whether a run is going, its summary or error |

Read endpoints only read SQLite (`desk/api/queries.py` -> Pydantic models in `schemas.py`).
`/brief` (M9), `/ask` (M10) and `/ownership` (M11) arrive with their milestones.

## M8 dashboard (`frontend/`, React + TypeScript + Vite + Recharts)
Dev: `uvicorn desk.api.main:app --port 8000` and `npm --prefix frontend run dev` -> http://localhost:5173.
The browser calls `/api/...` on the Vite server, which forwards to FastAPI (same origin, no CORS).
| View (hash route) | Shows |
|---|---|
| Holdings `#/holdings` | sortable table: rank, company, value, event count, latest event, LLM tone + FinBERT badge, disagreement and unverified warnings |
| Event feed `#/events` | filters (type, company, since); cards with summary, fields (click to see the exact quote, ✓/⚠), "why positive?" tone reason, SEC links |
| Company `#/company/<cik>` | holding info, sentiment-over-time chart (FinBERT line, LLM tone dashed), full timeline |
| Status `#/status` | last run, filings, errors, cost; run history; "Run pipeline now" (polls every 3 s while running) |
| Morning Brief `#/brief` | filings since the previous business day: needs-attention list, companies by position size, quiet holdings; date picker, print/PDF, email-ready HTML link |
| Ask `#/ask` | question box, optional company filter, answer with verified/unverified citations linking to SEC, "show sources" toggle with the retrieved passages |
| Ownership `#/ownership` | Anson's own 13D/13G reports: latest per company or every report; stake %, 13D active / 13G passive, exit status, "top-15 holding" badge, "not parsed" flag, lag note |
`src/api.ts` mirrors `desk/api/schemas.py`; `src/router.ts` is a 30-line hash router.

## Modules
| File | Role |
|---|---|
| `desk/config.py` | pydantic-settings `Settings`; secrets as `SecretStr` so they never print |
| `desk/log.py` | logging format; silences httpx request logs |
| `desk/sec/client.py` | the only code that talks to SEC |
| `desk/llm.py` | the only code that talks to an LLM |
| `desk/db.py` | SQLAlchemy models + engine (data/desk.sqlite) |
| `desk/sec/parse.py` | pure parsers: submissions rows, 13F info table, filing index, 13D/13G (XML + text), subject company |
| `desk/pipeline/match.py` | 13F name -> CIK matcher |
| `desk/pipeline/holdings.py` | M2 stage |
| `desk/pipeline/filings.py` | M3 stage |
| `desk/pipeline/classify.py` | item-code rules, field lists, prompt, LLM output schema |
| `desk/pipeline/verify.py` | quote and number checks (pure code) |
| `desk/pipeline/analyze.py` | M4 stage; writes events, fields, runs |
| `desk/pipeline/sentiment.py` | M5 stage: FinBERT score + disagreement flag |
| `desk/pipeline/full.py` | all stages in order, indexes new filings for Ask, then saves the brief |
| `desk/pipeline/ownership.py` | M11 stage: Anson's 13D/13G reports (XML exact, older text by pattern) into the `ownership` table |
| `desk/ask.py` | M10 Ask (RAG): 180-word chunks in ChromaDB (embedded, data/chroma/), local embeddings, cited answers with quote checks |
| `desk/brief.py` | M9 Morning Brief: built from stored, checked data (no LLM); JSON + standalone HTML in data/briefs/ |
| `desk/api/main.py` | FastAPI app and routes |
| `desk/api/queries.py` | DB rows -> response models |
| `desk/api/schemas.py` | response models (also the /docs schema) |
| `desk/pipeline/run.py` | CLI entry point for stages |

## Checks
- `python -m desk.sec.client`: fetches Anson's submissions JSON, then reads it again from cache
- `python -m desk.llm`: one tiny real LLM call
- `python -m desk.pipeline.run --stage brief [--date YYYY-MM-DD]`: writes that day's brief
- `python -m desk.pipeline.run --stage ask --question "..."`: one cited answer from the terminal

## Ownership (M11)
Anson's submissions list -> every `SC 13D/13G[/A]` (free text, until 2024) and `SCHEDULE 13D/13G[/A]` (XML, 2025 on). XML: issuer, CUSIP, event date and each reporting person's % read exactly; the stake is the highest % among persons named "Anson..." (group filings also list partner funds). Text: % from the cover-page row "percent of class represented by amount in row 9/11" (highest across cover pages), issuer from the filing index page's "(Subject)" block; blank + note when not found. `GET /ownership?view=latest|all`; latest = newest report per issuer with status 5% or more / below 5% (exit) / not parsed. CLI `--stage ownership`.

## Ask (M10)
1. Index: each filing's press release and body -> 180-word chunks (30-word overlap) -> all-MiniLM-L6-v2 embeddings (local ONNX model, CPU) -> ChromaDB with accession/company/form/date/url metadata. New filings only; runs inside the pipeline (`--stage index` alone).
2. Question -> same embedding -> 8 nearest chunks (optionally one company via `cik`).
3. LLM (prompt `ask-v1`) answers only from those numbered excerpts with accession + verbatim quote per fact, or `found=false`.
4. Code checks each quote against the retrieved text of the cited accession (`verify.check_field`); not-found answers are replaced by exactly "Not found in the filings."; unverified citations produce a warning.
`POST /ask {question, cik?}`; CLI `--stage ask --question "..." [--cik N]`.

## Schedule (M9)
`SCHEDULE_ENABLED=true` starts an APScheduler job inside the API process: weekdays at `SCHEDULE_TIME` (default 06:30, `SCHEDULE_TIMEZONE` America/Toronto) it calls the same `start_pipeline_run()` as the button, so the schedule and a click can never run at once. The run ends by saving the brief. `GET /brief?date=&format=json|html` serves it.
- CI (`.github/workflows/ci.yml`): ruff, mypy, pytest on every PR; no network or secrets needed

## Docker (M12)
```
docker compose up --build
  api  (Dockerfile)            python:3.12-slim + requirements.txt (CPU torch), uvicorn :8000
       env_file .env           secrets at run time, never in the image
       ./data -> /app/data     same DB, cache, text, index and briefs as local runs
       models -> /root/.cache  FinBERT + MiniLM downloaded once (named volume)
  ui   (frontend/Dockerfile)   npm build -> nginx; /api/* proxied to api:8000
       127.0.0.1:8080          localhost only (pipeline trigger has no auth)
```
File paths in the DB are stored with forward slashes so the same `data/` works on Windows and in the Linux container.
CI builds both images (`docker` job) on every PR.

## Evaluation (M12)
`python -m eval.run [--ask]` -> Markdown table: quote verification rates, item-code rule vs LLM type, FinBERT vs LLM tone, tokens/cost per filing, ownership parse rate, Ask question set (`eval/ask_questions.json`), and accuracy once `eval/labels.json` has hand labels.

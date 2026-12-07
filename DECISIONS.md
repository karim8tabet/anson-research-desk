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

## M2 – holdings (2026-12-06)
- `companies` keyed by CUSIP, not CIK (spec): 13F gives CUSIP; CIK is only known after matching and may stay NULL.
- Equity = no putCall, share type SH, titleOfClass in {Equity, ADR} (configurable); titleOfClass is filer free text, so an explicit allow-list beats guessing from words.
- Sum rows by CUSIP before ranking: one issuer can appear on several rows (different managers/discretion).
- Latest original 13F-HR; a same-period 13F-HR/A is logged and listed, not merged (it can restate or only add rows).
- 13F `value` used as dollars (SEC switched from thousands in 2023); test checks the sum against the cover page total.
- Matcher: unique exact normalized name is accepted; fuzzy needs >= 92 and a 3-point gap over any other CIK. A wrong CIK poisons every later step, so doubt goes to review.
- Exact-match rule added after the live run flagged "Cantor Equity Partners I" vs "IV" (100 vs 98): identical after normalization is not a guess.
- Stdlib ElementTree for 13F XML: no new dependency; source is SEC.
- Test fixtures are real EDGAR responses (or subsets of them), never hand-made filings.

## M3 – filings (2026-12-06)
- Find the press release by the "Type" column of `<accession>-index.html` (EX-99.1), not by file name: names are free-form per filer (`mtch8-k20261102ex991.htm`, `d433495dex991.htm`).
- Accept `EX-99.1`, `EX-99.01` or a lone `EX-99`; anything else (EX-99.2 slides etc.) is ignored for now.
- 8-K and 6-K (user decision): Algonquin (Canadian) files 6-Ks, not 8-Ks, so with 8-K only it showed 0 news. 6-Ks have no item codes, so M4 classifies them with the LLM alone (baseline label "Other").
- Skip accessions already in `filings`: reruns download nothing new (also cached on disk).
- One DB transaction per filing: a crash mid-run keeps everything finished so far.
- Per-filing errors are recorded and printed, never swallowed; nothing is filled in for a failed download.
- Holdings without a confirmed CIK are skipped and listed, not guessed.
- `html_to_text` removes `ix:header` (hidden XBRL facts) so the LLM and quote checks see only the visible document.
- BeautifulSoup with the built-in html.parser: no lxml dependency needed.

## M4 – classify, extract, verify (2026-12-06)
- One LLM call per filing returns type + summary + fields + tone: Groq's free tier allows ~8k tokens/minute, so a second pass for tone (M5) would double the time and tokens. M5 adds FinBERT next to this tone.
- Rules first: item codes give `rule_type`; the LLM's `event_type` is stored next to it, so disagreements are visible and M6 can score rules-only vs LLM.
- Item codes are "strong evidence" in the prompt (v3). With "just a hint" (v2), Match's results 8-K came back "Other" because its press release is mostly footnotes.
- Only the relevant part is sent: from the first "Item x.xx" to SIGNATURE, plus the start of the press release; cover pages and signature blocks waste tokens.
- Quotes are checked against the full filing, not the truncated prompt text, so truncation never makes a real quote fail.
- Exact substring match first (score 100), fuzzy `partial_ratio` only as fallback: fast on long filings, and exact is the common case.
- Quotes with "..." are split and every piece must match: the first live run showed the model stitching distant phrases, which fuzzy matching let through at 95.
- A field is verified only if its numbers also appear in the quote: a real quote next to a wrong number is still wrong.
- Unverified fields are kept with their score and shown with a warning, not deleted: the analyst decides.
- `reasoning_effort=low`: classification and copying quotes don't need long hidden reasoning, and reasoning tokens count against the limit.
- Prompt version is part of the cache key: changing the prompt re-runs filings instead of reusing old answers.
- `cost_usd` uses configurable per-million prices, 0 by default (free tier). No price is assumed.
- Console output forced to UTF-8: filings contain characters (non-breaking hyphens) the Windows console can't print.
- Placeholder values ("N/A", "not stated", ...) are dropped, not stored as unverified: they are blanks, not facts. Seen live on an Algonquin asset sale (price_per_share=N/A).
- First full run (38 filings, 13 min, 92.6k tokens in / 15.9k out): 149/157 fields verified (95%). The 8 failures were real problems the checker caught: dates the model inferred ("effective October 13, 2026" from a quote saying "the Separation Date"), reworded values ("Q3" for "Third Quarter"), quotes stitched from table cells.

## M5 – sentiment (2026-12-06)
- FinBERT runs locally on CPU (PyTorch CPU build): free, deterministic, no rate limits; a second opinion that doesn't share the LLM's failure modes.
- Score = mean of P(positive) - P(negative) over sentences, so it lands in [-1, 1] as the spec asks; neutral sentences pull it toward 0.
- Label threshold 0.1 chosen up front and not tuned on these 38 filings (tuning on the data you report would overstate agreement). M6 can measure it against hand labels.
- Legal boilerplate (forward-looking statements, safe harbor) is dropped before scoring: it's in every release and FinBERT reads "risks and uncertainties" as negative.
- Table rows are skipped (mostly numbers): FinBERT is trained on sentences, not spreadsheets.
- Press release first, 8-K body when there is none: the release is where the company's own framing is.
- Separate `sentiment` table instead of new columns on `events`: SQLite can't add columns via create_all, and re-running sentiment never touches LLM results.
- Disagreement = labels differ. Live: 10/38. Typical pattern: FinBERT reads upbeat release wording (TMC +0.18) while the LLM weighs the facts (net loss -> negative); or FinBERT sees only neutral legal text in short 8-Ks (Tesla vote, Uniti credit line).
- pip-audit can't audit the CPU torch build (it comes from download.pytorch.org, not PyPI); everything else: no known vulnerabilities.

## M7 – API (2026-12-06)
- M6 (evaluation) deferred by user decision: it needs 30 hand-labelled filings; API and dashboard first so there is something to demo.
- FastAPI: request validation (bad dates -> 422), response models and free interactive docs at /docs.
- Only endpoints with real data now; /brief, /ask, /ownership are added in M9-M11 instead of returning placeholders.
- Read endpoints never call SEC or the LLM: the page stays fast and costs nothing; only the pipeline does network work.
- POST /pipeline/run uses a background thread plus a lock: returns 202 at once, a second click gets 409 instead of a duplicate run; failures are kept and shown on /pipeline/status.
- No auth yet: local tool. Before deploying (M12) the trigger endpoint needs a token, since it spends LLM quota.
- CORS allows only the Vite dev server (localhost:5173).
- Tests override the DB dependency with a temp SQLite seeded from the real Match Group 8-K; the pipeline is faked in trigger tests so they don't hit SEC or Groq.

## M8 – dashboard (2026-12-06)
- Four of seven views now (Holdings, Event feed, Company, Status); Brief, Ask, Ownership come with the milestones that create their data, not as empty screens.
- Vite dev proxy `/api` -> FastAPI: one origin for the browser, so no CORS in development.
- Hash routes (`#/company/1045810`) instead of a router library: shareable links, works on any static host, ~30 lines.
- No UI kit: plain CSS, dense tables, tabular numbers; badges for tone (LLM), score (FinBERT), "disagree" and "⚠ unverified".
- Quotes hidden behind a click on each field: the card stays short, proof is one click away; unverified fields are tinted amber.
- Both sentiment signals shown side by side (badges and chart), never merged into one number.
- Holdings header says "these 15 total $544.8M", not just the total, so it isn't read as the whole $1.82B 13F.
- Frontend tests: Vitest + Testing Library (sorting, warnings, quote expand, disagreement badge, routes); CI runs typecheck, tests and build.
- Checked live in a browser against the real API: all four views, the M&A filter, quote expansion, and "Run pipeline now" (run #4 appeared, button re-enabled).

## M9 – Morning Brief and schedule (2026-12-06)
- The brief adds no new model output: it re-uses stored summaries and only quote-verified fields; unverified fields are listed under "Needs attention" instead of shown as facts.
- Window = since the previous business day (Monday covers Friday + weekend), matching how a desk reads news each morning.
- Ordered by position size (13F rank) so the biggest exposures come first; holdings with no filings listed as "quiet" so silence is visible.
- Standalone HTML with inline CSS: can be emailed or printed to PDF without the dashboard; the dashboard view prints via the browser (no PDF library).
- Schedule runs inside the API process (APScheduler, already widely used) instead of OS cron/Task Scheduler: one process to deploy, and it shares the run lock with the button. Off by default so tests and dev runs never hit SEC or Groq by surprise.
- JSON field is `day`, not `date`: a field named `date` hides the `date` type in Pydantic/mypy.
- Brief built per request from the DB (cheap SQLite reads); files in data/briefs/ are an archive of what each run produced.
- Checked live: Nov 25 brief shows 4 real events (Five9 acquisition first, rank #1), one FinBERT/LLM disagreement flagged.

## M10 – Ask / RAG (2026-12-06)
- ChromaDB (spec) used embedded only (PersistentClient, a local folder), telemetry off. pip-audit lists 4 open advisories in chromadb 1.5.9 with no fix yet (CVE-2026-45829 critical, -45830, -45831, -45833): all in Chroma's server HTTP API and auth providers, which we never start. Decided with the user to keep it; re-check before deploying (M12).
- Embeddings computed by us (Chroma's bundled all-MiniLM-L6-v2, ONNX on CPU, ~80 MB once) and passed in; tests inject a word-hash embedder so CI downloads nothing.
- Chunks are 180 words, not the spec's ~500: the model reads only 256 tokens (~190 words), so 500-word chunks left 60% of each chunk unsearchable. Live symptom: "What dividend did Match Group declare?" -> "Not found" (the sentence was at word 354). After the fix: answered with 2 verified quotes. 728 chunks for 38 filings; 8 retrieved per question.
- The LLM may answer only from the numbered excerpts; when it says found=false the answer text is replaced by exactly "Not found in the filings." so a guess can't slip through.
- Every citation is checked in code against the retrieved text of the accession it names (same check as M4 fields); a citation to an accession that wasn't retrieved is unverified. Unverified citations are shown with a warning, never hidden.
- Quotes joined with "..." still appear despite the prompt; as in M4, each piece must match on its own.
- Answers are cached per question + retrieved chunk ids, so asking again costs nothing.
- Live: Five9/Level AI $325M (verified), Lionsgate executive contracts with company filter (3 verified), Anson's return -> "Not found in the filings."
- Dev note: when Vite restarts itself after a branch switch, its /api proxy can stop working (requests get index.html); restart the dev server.

## M11 – Ownership tracker (2026-12-06)
- Scope decided with the user: all 373 of Anson's 13D/13G reports. 110 XML (Feb 2025 on) read exactly; 263 older free-text ones read by pattern, stake left blank + "not parsed" when the pattern isn't there (never guessed).
- Live: 373 saved, 0 failures; stake found in 256/263 old ones. The 7 blanks are one Feb 2020 batch that writes the stake as a bare "0" without "%" (exit reports); accepting bare numbers would risk reading the next cover-page row number ("12") as a stake, so they stay blank with a link.
- Stake = Anson's own row: group 13Ds list partners (e.g. MEI Pharma: Cable Car 0.1%, Anson Funds Management 3.7%); the highest % among "Anson..." persons is used, as all Anson entities report the same aggregated position. Old text filings: highest % across cover pages (persons not mapped).
- "below 5% (exit)": the latest report shows under 5%; that amendment is how a filer reports it no longer has a reportable stake. Latest view: 27 stakes at 5%+, 112 exits, 6 not parsed, 3 overlap the top-15 13F holdings.
- Issuer for old filings comes from the filing index page ("Subject" company), one extra cached request each; ~640 requests on the first run (2 min), only new filings after.
- Lag note on the page: 13D/13G are filed days to weeks after the change, so internal records are always ahead.
- Tests that call run_all stub every stage by name; a new stage must be added there too, or the test reaches the real SEC (happened once while building M11 and hung pytest).

## M12 – Ship (2026-12-06)
- No cloud deploy (decided with the user): free tiers (~512 MB) can't hold FinBERT + the search index, and deploying needs the user's accounts. Docker locally + a 2-minute demo video (script in docs/demo.md) instead.
- Docker UI port bound to 127.0.0.1 only: the pipeline trigger has no auth and spends LLM quota.
- `.env` passed at run time via env_file and excluded by .dockerignore: secrets never enter an image. CI builds the images with `docker build` (compose would require .env).
- Stored file paths switched to forward slashes (Windows wrote backslashes, which Linux reads as part of the filename); existing rows converted once (backup: data/desk.sqlite.bak-m12).
- Evaluation without labels (decided with the user): quote checks, rule-vs-LLM agreement (23/24 where item codes apply), FinBERT-vs-LLM agreement (28/38), tokens per filing (2.4k in / 0.4k out), Ask set 6/6. Accuracy needs eval/labels.json (format in eval/README.md).
- Ask question set expectations were taken from the filings themselves (answers with verified quotes in M10) plus two questions the filings can't answer.
- pip-audit at ship time: only the 4 known chromadb server-mode advisories (embedded use, not exposed); npm audit: 0.
- Screenshots taken with headless Edge (the in-app browser pane cropped them).

# Anson Research Desk

A research tool prototype for a hedge fund desk. It reads **Anson Funds' own public SEC filings** to find what the fund holds, watches those companies for new filings, and turns each filing into a short, checked summary: what happened, the key numbers, and a quote from the filing that proves each number. On top of that: a morning brief, a question box that answers only from the filings, and a tracker of the fund's own 5%+ ownership reports.

Public SEC data only. Built in 12 milestones; every design choice is logged in [DECISIONS.md](DECISIONS.md), the internals in [ARCHITECTURE.md](ARCHITECTURE.md).

## The problem

An analyst covering a portfolio has to notice when any held company files something (a merger, a financing, an earnings release, a board change), read it, pull out the numbers that matter and judge the tone, every morning, for every name. Language models can do the reading, but they also make things up. This desk lets the model do the first pass and **checks every number against the filing text in code**, so what the analyst sees is either backed by a verbatim quote or clearly flagged.

## User stories

- As an analyst, I open **Holdings** and see the fund's top positions, each with its latest event, tone, and a warning when something couldn't be verified.
- As an analyst, I read the **Morning Brief**: everything filed since the previous business day, biggest positions first, with the items that need a human look at the top. I can print it or send it as HTML.
- As an analyst, I filter the **Event feed** by type, company or date and click any number to see the sentence it came from, with a link to the SEC filing.
- As an analyst, I open a **Company** page for its timeline and how its tone has moved.
- As an analyst, I **Ask** a question ("How much did Five9 pay for Level AI?") and get an answer with quotes, or "Not found in the filings." instead of a guess.
- As operations, I check the **Ownership** page for the fund's own 13D/13G reports (stakes above 5%) and **Status** for pipeline runs, errors and cost.

## Screenshots

| Holdings | Morning Brief |
|---|---|
| ![Holdings](docs/screenshots/holdings.png) | ![Morning Brief](docs/screenshots/brief.png) |
| **Company** | **Event feed** |
| ![Company](docs/screenshots/company.png) | ![Event feed](docs/screenshots/events.png) |
| **Ownership** | **Status** |
| ![Ownership](docs/screenshots/ownership.png) | ![Status](docs/screenshots/status.png) |

## How it works

```mermaid
flowchart LR
    SEC[(SEC EDGAR)] -->|13F holdings| H[Holdings<br/>top 15, name→CIK match]
    SEC -->|8-K / 6-K + press releases| F[Filings<br/>saved as text]
    SEC -->|Anson's 13D/13G| O[Ownership<br/>XML exact, old text by pattern]
    H --> F
    F --> A[Analyze<br/>LLM: type, summary, fields + quotes]
    A --> V{Verify in code<br/>quote in filing? numbers match?}
    F --> S[Sentiment<br/>FinBERT, local]
    F --> I[Index<br/>180-word chunks → ChromaDB]
    V --> DB[(SQLite)]
    S --> DB
    O --> DB
    DB --> B[Morning Brief]
    DB --> API[FastAPI]
    I --> Q[Ask: retrieve → LLM → quote check]
    Q --> API
    B --> API
    API --> UI[React dashboard]
```

- **LLM**: Groq `openai/gpt-oss-120b` behind one interface (`desk/llm.py`), JSON output validated with Pydantic, cached per filing, throttled to the free tier.
- **No unchecked model output reaches the analyst**: each field's quote is matched against the full filing text and its numbers must appear in the quote; unverified fields are tinted amber and left out of the brief.
- **Two independent tone signals**: the LLM's label and FinBERT (a finance sentiment model running locally); disagreements are flagged, never averaged away.
- **Ask** answers only from retrieved filing passages; when the model says the passages don't answer it, the reply is exactly "Not found in the filings."
- The full pipeline runs from the Status page, the CLI, or a weekday 06:30 schedule, and ends by writing the Morning Brief.

## Evaluation

`python -m eval.run --ask` on the live data (38 filings from the top 15 holdings, last 90 days):

| Metric | Result |
|---|---|
| Events analyzed | 38 |
| Fields with a verified quote | 149/157 (95%) |
| Events with every field verified | 30/38 (79%) |
| Tone quotes verified | 37/38 (97%) |
| LLM type = item-code rule (where the rule applies) | 23/24 (96%) |
| FinBERT agrees with LLM tone | 28/38 (74%) |
| Tokens per filing (in / out) | 2,437 / 417 |
| Cost per filing (Groq free tier) | $0.0000 |
| Ownership reports (old text: stake found) | 373 (256/263 (97%)) |
| Ask: correct answers | 4/4 (100%) |
| Ask: correct "not found" | 2/2 (100%) |
| Ask: citations verified | 7/7 (100%) |
| Event-type accuracy | needs labels (eval/labels.json) |
| Field accuracy | needs labels (eval/labels.json) |

What this does and doesn't show: the quote check proves a field is *in* the filing, not that it's the *right* field; accuracy against hand labels is the missing half ([eval/README.md](eval/README.md) has the label format). The 96% rule agreement is a cheap cross-check: where the 8-K item codes name the event, the LLM agrees in 23 of 24 cases. The Ask set is small (6 questions) and only shows the refusal rule works, not recall at scale. Paid-tier cost would be roughly 2.4k input + 0.4k output tokens per filing.

## Run it

Needs a `.env` (copy `.env.example`): `SEC_USER_AGENT="Your Name you@example.com"` (SEC requires a contact) and `GROQ_API_KEY`.

**Docker** (API + dashboard):

```
docker compose up --build
```

Dashboard at http://localhost:8080 (bound to this machine only). Data lives in `./data` (SQLite, SEC cache, filing text, search index, briefs); models download once into a Docker volume. Click **Run pipeline now** on the Status page for the first run (about 15 minutes on the free LLM tier).

**Local development**:

```
python -m venv .venv && .venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python -m desk.pipeline.run --stage all
.venv\Scripts\uvicorn desk.api.main:app --port 8000
npm --prefix frontend install && npm --prefix frontend run dev    # http://localhost:5173
```

Single stages: `--stage holdings|filings|ownership|analyze|sentiment|index|brief|ask`. Checks: `ruff check .`, `mypy`, `pytest`, `npm test` (CI runs all of them and builds both Docker images).

## Limitations

- **Public data, delayed.** 13F holdings are quarterly and up to 45 days old; long positions only; 13D/13G reports come days to weeks after the change. Internal records are always ahead.
- **No paid data**: no earnings call transcripts or market prices.
- **Checked is not correct.** A verified quote proves the text exists in the filing; a person should still review before acting. Accuracy against hand labels (M6) is pending.
- **Ask** retrieves 8 passages; questions that need many filings at once (e.g. "all financings this quarter") are better served by the event feed.
- **Ownership**: 7 old free-text reports (one 2020 batch) have no parseable stake and are shown as "not parsed".
- **Local tool, not a service**: no login; the pipeline trigger has no auth, so the Docker port is bound to localhost. ChromaDB has open advisories for its *server* mode, which is never started here (embedded use only).

## Roadmap

1. Hand-label 30 filings and report event-type and field accuracy (M6).
2. Auth on the API and a hosted deployment with a larger instance (FinBERT + index need more than free-tier memory).
3. Earnings transcripts and price reaction around each event.
4. Alerts (email/Slack) for high-priority event types on the largest positions.
5. Expand from the top 15 to all 13F equity positions, with per-sector views.

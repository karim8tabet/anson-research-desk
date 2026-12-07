"""FastAPI app. Run: uvicorn desk.api.main:app --reload   (docs at /docs)

Read endpoints only read SQLite; nothing here calls SEC or the LLM except POST /pipeline/run,
which starts the full pipeline in a background thread (one run at a time).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import date, datetime
from functools import lru_cache
from typing import Annotated, Any, Literal

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from desk.api import queries
from desk.api.schemas import (
    CompanyOut,
    EventOut,
    HoldingOut,
    OwnershipOut,
    PipelineStatus,
    RunOut,
)
from desk.ask import AskOut, FilingIndex, answer_question
from desk.brief import Brief, build_brief, render_html
from desk.config import Settings, get_settings
from desk.db import make_engine
from desk.llm import LLMClient, LLMError, LLMRateLimited, get_llm
from desk.log import setup_logging
from desk.pipeline import full

log = logging.getLogger(__name__)
setup_logging()

@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Start the daily schedule with the server when SCHEDULE_ENABLED=true."""
    scheduler = None
    s = get_settings()
    if s.schedule_enabled:
        hour, minute = (int(x) for x in s.schedule_time.split(":"))
        scheduler = BackgroundScheduler(timezone=s.schedule_timezone)
        scheduler.add_job(start_pipeline_run, CronTrigger(
            day_of_week="mon-fri", hour=hour, minute=minute, timezone=s.schedule_timezone))
        scheduler.start()
        log.info("daily pipeline scheduled: weekdays %s %s", s.schedule_time,
                 s.schedule_timezone)
    yield
    if scheduler:
        scheduler.shutdown(wait=False)


app = FastAPI(title="Anson Research Desk API", version="0.9.0", lifespan=lifespan)
# The Vite dev server (M8 dashboard) runs on another port, so the browser needs CORS.
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"],
                   allow_methods=["GET", "POST"], allow_headers=["*"])


@lru_cache
def get_engine() -> Engine:
    return make_engine(get_settings())


def get_db() -> Iterator[Session]:
    with Session(get_engine()) as db:
        yield db


DB = Annotated[Session, Depends(get_db)]


@app.get("/holdings", response_model=list[HoldingOut])
def list_holdings(db: DB) -> list[HoldingOut]:
    """Latest 13F top holdings, each with its newest event and sentiment."""
    return queries.holdings(db)


@app.get("/events", response_model=list[EventOut])
def list_events(db: DB, type: str | None = None, cik: int | None = None,
                since: date | None = None,
                limit: Annotated[int, Query(ge=1, le=1000)] = 200) -> list[EventOut]:
    """Event feed, newest first. Filters: type (e.g. M&A), cik, since (YYYY-MM-DD)."""
    return queries.events(db, event_type=type, cik=cik, since=since, limit=limit)


@app.get("/companies/{cik}", response_model=CompanyOut)
def get_company(cik: int, db: DB) -> CompanyOut:
    """One company's timeline: every event with its fields and quotes."""
    c = queries.company(db, cik)
    if c is None:
        raise HTTPException(404, f"no holding with CIK {cik}")
    return c


@app.get("/brief", response_model=Brief, responses={200: {"content": {"text/html": {}}}})
def get_brief(db: DB, day: Annotated[date | None, Query(alias="date")] = None,
              format: Literal["json", "html"] = "json") -> Brief | HTMLResponse:
    """Morning Brief for a day (default today): filings since the previous business day.
    format=html returns a standalone page that can be printed or emailed."""
    b = build_brief(db, day or datetime.now().date())
    return HTMLResponse(render_html(b)) if format == "html" else b


@lru_cache
def get_index() -> FilingIndex:
    return FilingIndex(get_settings().data_dir / "chroma")


@lru_cache
def get_ask_llm() -> LLMClient:
    return get_llm(get_settings())


class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=500)
    cik: int | None = None  # limit the search to one company


@app.post("/ask", response_model=AskOut)
def ask(body: AskIn, index: Annotated[FilingIndex, Depends(get_index)],
        llm: Annotated[LLMClient, Depends(get_ask_llm)],
        settings: Annotated[Settings, Depends(get_settings)]) -> AskOut:
    """Answer from the collected filings only, with checked quotes; otherwise
    "Not found in the filings." Costs one LLM call (cached for repeated questions)."""
    try:
        return answer_question(settings, llm, index, body.question.strip(), cik=body.cik)
    except LLMRateLimited as e:
        raise HTTPException(503, f"LLM rate limit reached, try later: {e}") from e
    except LLMError as e:
        raise HTTPException(502, f"LLM error: {e}") from e


@app.get("/ownership", response_model=list[OwnershipOut])
def list_ownership(db: DB, view: Literal["latest", "all"] = "latest") -> list[OwnershipOut]:
    """Anson's own 13D/13G reports. view=latest: newest report per company; view=all: every
    report. Public filings lag the fund's own records by days to weeks."""
    return queries.ownership(db, latest_only=view == "latest")


@app.get("/runs", response_model=list[RunOut])
def list_runs(db: DB) -> list[RunOut]:
    """Pipeline health: recent runs with filings processed, tokens, cost and errors."""
    return queries.runs(db)


# --- manual pipeline trigger ------------------------------------------------------------

class _PipelineState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.running = False
        self.started_at: datetime | None = None
        self.finished_at: datetime | None = None
        self.summary: dict[str, Any] | None = None
        self.error: str | None = None

    def status(self) -> PipelineStatus:
        return PipelineStatus(running=self.running, started_at=self.started_at,
                              finished_at=self.finished_at, last_summary=self.summary,
                              last_error=self.error)


pipeline_state = _PipelineState()


def _run_pipeline(settings: Settings, engine: Engine) -> None:
    try:
        pipeline_state.summary = full.run_all(settings, engine)
        pipeline_state.error = None
    except Exception as e:  # report any failure on /pipeline/status instead of losing it
        log.exception("pipeline run failed")
        pipeline_state.error = f"{type(e).__name__}: {e}"
    finally:
        pipeline_state.finished_at = datetime.now()
        pipeline_state.running = False


def start_pipeline_run() -> bool:
    """Start a background run unless one is going. Shared by the button and the schedule,
    so the two can never run at the same time."""
    with pipeline_state.lock:
        if pipeline_state.running:
            return False
        pipeline_state.running = True
        pipeline_state.started_at = datetime.now()
        pipeline_state.finished_at = None
    threading.Thread(target=_run_pipeline, args=(get_settings(), get_engine()),
                     daemon=True).start()
    return True


@app.post("/pipeline/run", response_model=PipelineStatus, status_code=202)
def trigger_pipeline() -> PipelineStatus:
    """Start a full run in the background. 409 if one is already running."""
    if not start_pipeline_run():
        raise HTTPException(409, "a pipeline run is already in progress")
    return pipeline_state.status()


@app.get("/pipeline/status", response_model=PipelineStatus)
def pipeline_status() -> PipelineStatus:
    return pipeline_state.status()

"""FastAPI app. Run: uvicorn desk.api.main:app --reload   (docs at /docs)

Read endpoints only read SQLite; nothing here calls SEC or the LLM except POST /pipeline/run,
which starts the full pipeline in a background thread (one run at a time).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from datetime import date, datetime
from functools import lru_cache
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from desk.api import queries
from desk.api.schemas import CompanyOut, EventOut, HoldingOut, PipelineStatus, RunOut
from desk.config import Settings, get_settings
from desk.db import make_engine
from desk.log import setup_logging
from desk.pipeline import full

log = logging.getLogger(__name__)
setup_logging()

app = FastAPI(title="Anson Research Desk API", version="0.7.0")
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


@app.post("/pipeline/run", response_model=PipelineStatus, status_code=202)
def trigger_pipeline() -> PipelineStatus:
    """Start a full run in the background. 409 if one is already running."""
    with pipeline_state.lock:
        if pipeline_state.running:
            raise HTTPException(409, "a pipeline run is already in progress")
        pipeline_state.running = True
        pipeline_state.started_at = datetime.now()
        pipeline_state.finished_at = None
    threading.Thread(target=_run_pipeline, args=(get_settings(), get_engine()),
                     daemon=True).start()
    return pipeline_state.status()


@app.get("/pipeline/status", response_model=PipelineStatus)
def pipeline_status() -> PipelineStatus:
    return pipeline_state.status()

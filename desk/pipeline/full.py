"""The whole pipeline in order: holdings -> filings -> ownership -> analyze -> sentiment ->
index -> brief."""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from desk.ask import FilingIndex, index_filings
from desk.brief import save_brief
from desk.config import Settings
from desk.llm import get_llm
from desk.pipeline.analyze import run_analyze
from desk.pipeline.filings import run_filings
from desk.pipeline.holdings import run_holdings
from desk.pipeline.ownership import run_ownership
from desk.pipeline.sentiment import run_sentiment
from desk.sec.client import SecClient

log = logging.getLogger(__name__)


def run_all(settings: Settings, engine: Engine) -> dict[str, Any]:
    """Each stage only does new work (cached downloads, skipped filings), so a daily run is
    cheap. Returns a short summary per stage."""
    with SecClient(settings) as sec:
        h = run_holdings(settings, sec, engine)
        f = run_filings(settings, sec, engine)
        o = run_ownership(settings, sec, engine)
    a = run_analyze(settings, get_llm(settings), engine)
    s = run_sentiment(settings, engine)
    ix = index_filings(settings, engine, FilingIndex(settings.data_dir / "chroma"))
    with Session(engine) as db:
        brief_path = save_brief(db, date.today(), settings.data_dir / "briefs")
    summary = {
        "holdings": {"report_date": str(h.report_date), "saved": h.saved,
                     "review": len(h.review)},
        "filings": {"new": f.filings_saved, "failures": f.failures},
        "ownership": {"new": o.saved, "failures": o.failures},
        "analyze": {"run_id": a.run_id, "processed": a.processed, "errors": a.errors,
                    "stopped_early": a.stopped_early},
        "sentiment": {"processed": s.processed, "disagreements": s.disagreements},
        "index": {"new_filings": ix.filings, "chunks": ix.chunks},
        "brief": str(brief_path),
    }
    log.info("pipeline finished: %s", summary)
    return summary

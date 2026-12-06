"""M4: classify each saved filing, extract fields with quotes, verify every quote."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from desk.config import Settings
from desk.db import Company, Event, FieldRow, Filing, Run
from desk.llm import LLMClient, LLMError, LLMRateLimited
from desk.pipeline.classify import (
    PROMPT_VERSION,
    SYSTEM,
    FilingAnalysis,
    baseline,
    build_user_prompt,
)
from desk.pipeline.verify import check_field, normalize

log = logging.getLogger(__name__)

# Placeholder values the model sometimes returns despite "omit the field". They are blanks,
# not facts, so they are dropped instead of being shown as unverified.
NOT_STATED = {"", "n/a", "na", "none", "null", "unknown", "not stated", "not disclosed",
              "not specified", "not available", "-"}


@dataclass
class AnalyzeResult:
    run_id: int
    processed: int = 0
    already_done: int = 0
    fields: int = 0
    fields_verified: int = 0
    stopped_early: str | None = None
    errors: list[str] = field(default_factory=list)


def _company_names(db: Session) -> dict[int, str]:
    return {c.cik: c.name for c in db.scalars(select(Company)) if c.cik is not None}


def analyze_one(settings: Settings, llm: LLMClient, f: Filing,
                company: str) -> tuple[Event, list[FieldRow]]:
    items = [i for i in f.items.split(",") if i]
    primary = Path(f.text_path).read_text(encoding="utf-8")
    ex99 = Path(f.ex99_text_path).read_text(encoding="utf-8") if f.ex99_text_path else None
    user = build_user_prompt(f.form, items, company, primary, ex99,
                             settings.llm_primary_chars, settings.llm_ex99_chars)
    a: FilingAnalysis = llm.complete_json(system=SYSTEM, user=user, schema=FilingAnalysis,
                                          cache_key=f"{f.accession}-{PROMPT_VERSION}").data

    # Quotes are checked against the full text, not just the part the model saw.
    doc = normalize(primary + "\n" + (ex99 or ""))
    rows = []
    for fld in a.fields:
        if normalize(fld.value) in NOT_STATED:
            log.info("%s dropped empty field %s=%r", f.accession, fld.name, fld.value)
            continue
        c = check_field(fld.value, fld.quote, doc, settings.quote_min_score)
        rows.append(FieldRow(accession=f.accession, name=fld.name, value=fld.value,
                             quote=fld.quote, quote_score=c.quote_score,
                             numbers_ok=c.numbers_ok, verified=c.verified))
        if not c.verified:
            log.warning("%s unverified field %s=%r (score %.0f, numbers_ok=%s)",
                        f.accession, fld.name, fld.value, c.quote_score, c.numbers_ok)
    tone_check = check_field("", a.tone_quote, doc, settings.quote_min_score)
    rule_label, rule_type = baseline(items)
    event = Event(accession=f.accession, rule_label=rule_label, rule_type=rule_type,
                  event_type=a.event_type, summary=a.summary, tone_llm=a.tone,
                  tone_reason=a.tone_reason, tone_quote=a.tone_quote,
                  tone_quote_verified=tone_check.verified,
                  verified=all(r.verified for r in rows), prompt_version=PROMPT_VERSION)
    return event, rows


def run_analyze(settings: Settings, llm: LLMClient, engine: Engine) -> AnalyzeResult:
    with Session(engine) as db, db.begin():
        run = Run(stage="analyze", started_at=datetime.now(), finished_at=None)
        db.add(run)
        db.flush()
        res = AnalyzeResult(run_id=run.id)
    with Session(engine) as db:
        names = _company_names(db)
        done = set(db.scalars(select(Event.accession)))
        todo = [f for f in db.scalars(select(Filing).order_by(Filing.filed_at.desc()))
                if f.accession not in done]
        db.expunge_all()
    res.already_done = len(done)
    log.info("%d filings to analyze (%d already done)", len(todo), len(done))

    for i, f in enumerate(todo, 1):
        try:
            event, rows = analyze_one(settings, llm, f, names.get(f.cik, str(f.cik)))
        except LLMRateLimited as e:
            res.stopped_early = str(e)
            log.error("stopping: %s", e)
            break
        except (LLMError, OSError) as e:
            res.errors.append(f"{f.accession}: {e}")
            log.error("%s: analysis failed: %s", f.accession, e)
            continue
        n_ok, etype = sum(r.verified for r in rows), event.event_type  # read before commit
        with Session(engine) as db, db.begin():
            db.add(event)
            db.add_all(rows)
        res.processed += 1
        res.fields += len(rows)
        res.fields_verified += n_ok
        log.info("[%d/%d] %s -> %s, %d/%d fields verified", i, len(todo), f.accession,
                 etype, n_ok, len(rows))

    u = llm.usage
    with Session(engine) as db, db.begin():
        run = db.get_one(Run, res.run_id)
        run.finished_at = datetime.now()
        run.filings_processed = res.processed
        run.llm_calls = u.calls
        run.llm_tokens_in = u.tokens_in
        run.llm_tokens_out = u.tokens_out
        run.cost_usd = round(u.tokens_in / 1e6 * settings.llm_price_in_per_m
                             + u.tokens_out / 1e6 * settings.llm_price_out_per_m, 6)
        run.errors = "\n".join(res.errors + ([res.stopped_early] if res.stopped_early else []))
    return res

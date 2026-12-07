"""Read-only queries that turn database rows into API responses."""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from desk.api.schemas import (
    CompanyOut,
    EventBrief,
    EventOut,
    FieldOut,
    HoldingOut,
    OwnershipOut,
    RunOut,
)
from desk.db import Company, Event, FieldRow, Filing, Holding, Ownership, Run, Sentiment


def events(db: Session, *, event_type: str | None = None, cik: int | None = None,
           since: date | None = None, limit: int = 200) -> list[EventOut]:
    q = (select(Filing, Event, Sentiment)
         .join(Event, Event.accession == Filing.accession)
         .outerjoin(Sentiment, Sentiment.accession == Filing.accession)
         .order_by(Filing.filed_at.desc(), Filing.accession))
    if event_type:
        q = q.where(Event.event_type == event_type)
    if cik is not None:
        q = q.where(Filing.cik == cik)
    if since:
        q = q.where(Filing.filed_at >= since)
    rows = db.execute(q.limit(limit)).all()
    accs = [f.accession for f, _, _ in rows]
    fields: dict[str, list[FieldOut]] = defaultdict(list)
    for fr in db.scalars(select(FieldRow).where(FieldRow.accession.in_(accs))
                         .order_by(FieldRow.id)):
        fields[fr.accession].append(FieldOut(name=fr.name, value=fr.value, quote=fr.quote,
                                             quote_score=fr.quote_score, verified=fr.verified))
    companies = {c.cik: c for c in db.scalars(select(Company)) if c.cik is not None}
    out = []
    for f, e, s in rows:
        c = companies.get(f.cik)
        out.append(EventOut(
            accession=f.accession, filed_at=f.filed_at, form=f.form, event_type=e.event_type,
            summary=e.summary, tone_llm=e.tone_llm,
            finbert_score=s.finbert_score if s else None,
            finbert_label=s.finbert_label if s else None,
            sentiment_disagrees=s.disagrees if s else None, verified=e.verified,
            cik=f.cik, company=c.name if c else str(f.cik), ticker=c.ticker if c else None,
            items=[i for i in f.items.split(",") if i], rule_type=e.rule_type, url=f.url,
            ex99_url=f.ex99_url, tone_reason=e.tone_reason, tone_quote=e.tone_quote,
            fields=fields[f.accession]))
    return out


def _brief(e: EventOut) -> EventBrief:
    return EventBrief(**e.model_dump(include=set(EventBrief.model_fields)))


def holdings(db: Session) -> list[HoldingOut]:
    latest = db.scalar(select(func.max(Holding.report_date)))
    if latest is None:
        return []
    all_events = events(db, limit=10_000)
    by_cik: dict[int, list[EventOut]] = defaultdict(list)
    for e in all_events:  # already newest first
        by_cik[e.cik].append(e)
    out = []
    for h, c in db.execute(select(Holding, Company).join(Company)
                           .where(Holding.report_date == latest).order_by(Holding.rank)):
        evs = by_cik.get(c.cik, []) if c.cik is not None else []
        out.append(HoldingOut(
            rank=h.rank, report_date=h.report_date, cusip=c.cusip, name=c.name,
            ticker=c.ticker, cik=c.cik, value_usd=h.value_usd, shares=h.shares,
            needs_review=c.needs_review, review_reason=c.review_reason, events=len(evs),
            unverified_fields=sum(not f.verified for e in evs for f in e.fields),
            latest_event=_brief(evs[0]) if evs else None))
    return out


def company(db: Session, cik: int) -> CompanyOut | None:
    c = db.scalar(select(Company).where(Company.cik == cik))
    if c is None:
        return None
    holding = next((h for h in holdings(db) if h.cik == cik), None)
    return CompanyOut(cik=cik, name=c.name, ticker=c.ticker, sec_name=c.matched_title,
                      holding=holding, events=events(db, cik=cik, limit=10_000))


def runs(db: Session, limit: int = 50) -> list[RunOut]:
    return [RunOut(id=r.id, stage=r.stage, started_at=r.started_at, finished_at=r.finished_at,
                   filings_processed=r.filings_processed, llm_calls=r.llm_calls,
                   llm_tokens_in=r.llm_tokens_in, llm_tokens_out=r.llm_tokens_out,
                   cost_usd=r.cost_usd, errors=[x for x in r.errors.splitlines() if x])
            for r in db.scalars(select(Run).order_by(Run.id.desc()).limit(limit))]


def _status(pct: float | None) -> str:
    if pct is None:
        return "not parsed"
    return "5% or more" if pct >= 5 else "below 5% (exit)"


def ownership(db: Session, latest_only: bool = True) -> list[OwnershipOut]:
    """Anson's 13D/13G reports, newest first. latest_only keeps the most recent report per
    issuer (by CIK, else name): the current public picture of each stake."""
    held = holdings(db)
    cusips = {h.cusip for h in held}
    ciks = {h.cik for h in held if h.cik is not None}
    out, seen = [], set()
    for o in db.scalars(select(Ownership).order_by(Ownership.filed_at.desc(),
                                                   Ownership.accession.desc())):
        key = o.issuer_cik or o.issuer_name or o.accession
        if latest_only and key in seen:
            continue
        seen.add(key)
        out.append(OwnershipOut(
            accession=o.accession, form=o.form,
            kind="13D active" if "13D" in o.form else "13G passive",
            filed_at=o.filed_at, event_date=o.event_date, issuer_name=o.issuer_name,
            issuer_cik=o.issuer_cik, cusip=o.cusip, stake_pct=o.stake_pct, shares=o.shares,
            status=_status(o.stake_pct), source=o.source, parse_note=o.parse_note,
            in_holdings=(o.cusip in cusips) or (o.issuer_cik in ciks), url=o.url))
    return out

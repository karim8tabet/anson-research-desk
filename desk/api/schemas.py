"""Response shapes. FastAPI validates every response against these and documents them at /docs."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel


class FieldOut(BaseModel):
    name: str
    value: str
    quote: str
    quote_score: float
    verified: bool


class EventBrief(BaseModel):
    accession: str
    filed_at: date
    form: str
    event_type: str
    summary: str
    tone_llm: str
    finbert_score: float | None
    finbert_label: str | None
    sentiment_disagrees: bool | None
    verified: bool  # every field's quote checked out


class EventOut(EventBrief):
    cik: int
    company: str
    ticker: str | None
    items: list[str]
    rule_type: str
    url: str  # the filing on sec.gov
    ex99_url: str | None  # its press release
    tone_reason: str
    tone_quote: str
    fields: list[FieldOut]


class HoldingOut(BaseModel):
    rank: int
    report_date: date
    cusip: str
    name: str
    ticker: str | None
    cik: int | None
    value_usd: int
    shares: int
    needs_review: bool
    review_reason: str | None
    events: int
    unverified_fields: int
    latest_event: EventBrief | None


class CompanyOut(BaseModel):
    cik: int
    name: str
    ticker: str | None
    sec_name: str | None
    holding: HoldingOut | None
    events: list[EventOut]  # newest first


class OwnershipOut(BaseModel):
    accession: str
    form: str
    kind: str  # "13D active" (may seek to influence the company) or "13G passive"
    filed_at: date
    event_date: date | None
    issuer_name: str | None
    issuer_cik: int | None
    cusip: str | None
    stake_pct: float | None
    shares: int | None
    status: str  # "5% or more", "below 5% (exit)" or "not parsed"
    source: str  # "xml" (exact) or "text" (read by pattern)
    parse_note: str | None
    in_holdings: bool  # also one of the top 13F holdings tracked by the desk
    url: str


class RunOut(BaseModel):
    id: int
    stage: str
    started_at: datetime
    finished_at: datetime | None
    filings_processed: int
    llm_calls: int
    llm_tokens_in: int
    llm_tokens_out: int
    cost_usd: float
    errors: list[str]


class PipelineStatus(BaseModel):
    running: bool
    started_at: datetime | None
    finished_at: datetime | None
    last_summary: dict[str, object] | None
    last_error: str | None

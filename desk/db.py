"""SQLite via SQLAlchemy 2.x. Tables are added milestone by milestone."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Float, ForeignKey, Integer, String, Text, create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from desk.config import Settings


class Base(DeclarativeBase):
    pass


class Company(Base):
    """One 13F issuer. Keyed by CUSIP because that's what 13F gives us; CIK is matched later
    and stays NULL when the match isn't confident (needs_review=True)."""

    __tablename__ = "companies"
    cusip: Mapped[str] = mapped_column(String(9), primary_key=True)
    name: Mapped[str]  # issuer name as written in the 13F
    cik: Mapped[int | None] = mapped_column(Integer, index=True)
    ticker: Mapped[str | None]
    matched_title: Mapped[str | None]  # SEC's name for the matched CIK
    match_score: Mapped[float | None] = mapped_column(Float)
    needs_review: Mapped[bool]
    review_reason: Mapped[str | None]


class Holding(Base):
    __tablename__ = "holdings"
    report_date: Mapped[date] = mapped_column(primary_key=True)
    cusip: Mapped[str] = mapped_column(ForeignKey("companies.cusip"), primary_key=True)
    accession: Mapped[str]  # the 13F-HR this row came from
    value_usd: Mapped[int]
    shares: Mapped[int]
    rank: Mapped[int]


class Filing(Base):
    """One 8-K. Raw HTML stays in the SEC cache (raw_path); readable text is saved next to it."""

    __tablename__ = "filings"
    accession: Mapped[str] = mapped_column(primary_key=True)
    cik: Mapped[int] = mapped_column(Integer, index=True)
    form: Mapped[str]
    filed_at: Mapped[date]
    items: Mapped[str]  # comma-separated 8-K item codes
    url: Mapped[str]
    raw_path: Mapped[str]
    text_path: Mapped[str]
    ex99_url: Mapped[str | None]  # press release (Exhibit 99.1), when the filing has one
    ex99_text_path: Mapped[str | None]


class Event(Base):
    """What a filing is about. rule_* come from item codes; the rest from the LLM."""

    __tablename__ = "events"
    accession: Mapped[str] = mapped_column(ForeignKey("filings.accession"), primary_key=True)
    rule_label: Mapped[str]
    rule_type: Mapped[str]
    event_type: Mapped[str]
    summary: Mapped[str] = mapped_column(Text)
    tone_llm: Mapped[str]
    tone_reason: Mapped[str] = mapped_column(Text)
    tone_quote: Mapped[str] = mapped_column(Text)
    tone_quote_verified: Mapped[bool]
    verified: Mapped[bool]  # True only if every field's quote checked out
    prompt_version: Mapped[str]


class FieldRow(Base):
    __tablename__ = "fields"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    accession: Mapped[str] = mapped_column(ForeignKey("filings.accession"), index=True)
    name: Mapped[str]
    value: Mapped[str] = mapped_column(Text)
    quote: Mapped[str] = mapped_column(Text)
    quote_score: Mapped[float]
    numbers_ok: Mapped[bool]
    verified: Mapped[bool]


class Sentiment(Base):
    """FinBERT score per filing (M5). Own table so re-running sentiment never touches events."""

    __tablename__ = "sentiment"
    accession: Mapped[str] = mapped_column(ForeignKey("filings.accession"), primary_key=True)
    finbert_score: Mapped[float]  # -1 (negative) .. +1 (positive)
    finbert_label: Mapped[str]
    sentences: Mapped[int]  # how many sentences were scored
    source: Mapped[str]  # "press release" or "filing"
    disagrees: Mapped[bool]  # FinBERT label != LLM tone label


class Ownership(Base):
    """One of Anson's own 13D/13G reports (filed when it owns more than 5% of a company).
    stake_pct is None when it could not be read; parse_note says why."""

    __tablename__ = "ownership"
    accession: Mapped[str] = mapped_column(primary_key=True)
    form: Mapped[str]  # SCHEDULE 13G, SC 13D/A, ...
    filed_at: Mapped[date] = mapped_column(index=True)
    event_date: Mapped[date | None]
    issuer_name: Mapped[str | None]
    issuer_cik: Mapped[int | None] = mapped_column(Integer, index=True)
    cusip: Mapped[str | None]
    stake_pct: Mapped[float | None] = mapped_column(Float)
    shares: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str]  # "xml" (exact fields) or "text" (read by pattern)
    parse_note: Mapped[str | None]
    url: Mapped[str]


class Run(Base):
    __tablename__ = "runs"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    stage: Mapped[str]
    started_at: Mapped[datetime]
    finished_at: Mapped[datetime | None]
    filings_processed: Mapped[int] = mapped_column(default=0)
    llm_calls: Mapped[int] = mapped_column(default=0)
    llm_tokens_in: Mapped[int] = mapped_column(default=0)
    llm_tokens_out: Mapped[int] = mapped_column(default=0)
    cost_usd: Mapped[float] = mapped_column(default=0.0)
    errors: Mapped[str] = mapped_column(Text, default="")  # one per line


def make_engine(settings: Settings) -> Engine:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{settings.data_dir / 'desk.sqlite'}")
    Base.metadata.create_all(engine)
    return engine

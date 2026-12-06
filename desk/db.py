"""SQLite via SQLAlchemy 2.x. Tables are added milestone by milestone."""

from __future__ import annotations

from datetime import date

from sqlalchemy import Float, ForeignKey, Integer, String, create_engine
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


def make_engine(settings: Settings) -> Engine:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{settings.data_dir / 'desk.sqlite'}")
    Base.metadata.create_all(engine)
    return engine

"""M2: latest 13F-HR -> top-N equity holdings -> matched companies, saved to SQLite."""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import delete
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from desk.config import Settings
from desk.db import Company, Holding
from desk.pipeline.match import CompanyMatcher
from desk.sec.client import SecClient
from desk.sec.parse import (
    FilingRef,
    InfoTableRow,
    archive_dir,
    find_info_table,
    parse_info_table,
    recent_filings,
)

log = logging.getLogger(__name__)

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"


class HoldingsError(RuntimeError):
    pass


@dataclass
class HoldingsResult:
    accession: str
    report_date: date
    rows: int
    saved: int
    review: list[tuple[int, str, str, str | None]] = field(default_factory=list)
    amendments: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Position:
    cusip: str
    issuer: str
    value_usd: int
    shares: int


def is_equity(row: InfoTableRow, classes: set[str]) -> bool:
    return row.put_call is None and row.share_type == "SH" and row.title_of_class in classes


def top_positions(rows: list[InfoTableRow], classes: set[str], n: int) -> list[Position]:
    """Keep equity rows, sum by CUSIP (one issuer can have several rows), rank by value."""
    skipped = Counter(r.put_call or r.title_of_class for r in rows if not is_equity(r, classes))
    log.info("13F rows: %d total, skipped %s", len(rows), dict(skipped))
    agg: dict[str, Position] = {}
    for r in rows:
        if not is_equity(r, classes):
            continue
        p = agg.get(r.cusip)
        agg[r.cusip] = Position(r.cusip, p.issuer if p else r.issuer,
                                (p.value_usd if p else 0) + r.value_usd,
                                (p.shares if p else 0) + r.shares)
    return sorted(agg.values(), key=lambda p: p.value_usd, reverse=True)[:n]


def latest_13f(submissions: dict[str, Any]) -> tuple[FilingRef, list[FilingRef]]:
    """Latest original 13F-HR, plus any 13F-HR/A for the same period (reported, not merged)."""
    originals = recent_filings(submissions, {"13F-HR"})
    if not originals:
        raise HoldingsError("no 13F-HR in the fund's submissions")
    latest = originals[0]
    amendments = [a for a in recent_filings(submissions, {"13F-HR/A"})
                  if a.report_date == latest.report_date]
    return latest, amendments


def run_holdings(settings: Settings, sec: SecClient, engine: Engine) -> HoldingsResult:
    subs = sec.submissions(settings.anson_cik)
    filing, amendments = latest_13f(subs)
    for a in amendments:
        log.warning("13F-HR/A %s filed %s for the same period; not merged, review it",
                    a.accession, a.filed)
    base = archive_dir(settings.anson_cik, filing.accession)
    table = find_info_table(sec.get_json(base + "index.json"))
    if table is None:
        raise HoldingsError(f"could not identify the info table XML in {base}")
    rows = parse_info_table(sec.get_bytes(base + table))
    top = top_positions(rows, settings.equity_classes, settings.top_n_holdings)

    matcher = CompanyMatcher(sec.get_json(TICKERS_URL), settings.match_min_score,
                             settings.match_min_gap)
    report_date = filing.report_date or filing.filed
    review: list[tuple[int, str, str, str | None]] = []
    with Session(engine) as db, db.begin():
        db.execute(delete(Holding).where(Holding.report_date == report_date))
        for rank, p in enumerate(top, start=1):
            m = matcher.match(p.issuer)
            db.merge(Company(cusip=p.cusip, name=p.issuer, cik=m.cik, ticker=m.ticker,
                             matched_title=m.title, match_score=m.score,
                             needs_review=m.needs_review, review_reason=m.reason))
            db.add(Holding(report_date=report_date, cusip=p.cusip, accession=filing.accession,
                           value_usd=p.value_usd, shares=p.shares, rank=rank))
            if m.needs_review:
                review.append((rank, p.issuer, p.cusip, m.reason))
                log.warning("needs review: #%d %s (%s): %s", rank, p.issuer, p.cusip, m.reason)
    return HoldingsResult(filing.accession, report_date, len(rows), len(top), review,
                          [a.accession for a in amendments])

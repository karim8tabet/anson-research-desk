"""M3: for each matched holding, save recent 8-Ks and their press releases as text."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from desk.config import Settings
from desk.db import Company, Filing, Holding
from desk.sec.client import SecClient, SecError, cache_path
from desk.sec.parse import (
    FilingRef,
    archive_dir,
    html_to_text,
    parse_filing_index,
    press_release,
    recent_filings,
)

log = logging.getLogger(__name__)


@dataclass
class FilingsResult:
    companies: int = 0
    filings_saved: int = 0
    already_had: int = 0
    with_press_release: int = 0
    per_company: dict[str, int] = field(default_factory=dict)
    skipped_unmatched: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)


def current_holdings(db: Session) -> list[Company]:
    latest = db.scalar(select(func.max(Holding.report_date)))
    return list(db.scalars(select(Company).join(Holding)
                           .where(Holding.report_date == latest).order_by(Holding.rank)))


def _save_text(settings: Settings, cik: int, accession: str, name: str, html: str) -> Path:
    path = settings.data_dir / "text" / str(cik) / accession / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html_to_text(html), encoding="utf-8")
    return path


def fetch_one(settings: Settings, sec: SecClient, cik: int, f: FilingRef) -> Filing:
    base = archive_dir(cik, f.accession)
    url = base + f.primary_document
    text_path = _save_text(settings, cik, f.accession, "primary.txt", sec.get_text(url))
    ex_url = ex_path = None
    ex = press_release(parse_filing_index(sec.get_text(base + f"{f.accession}-index.html")))
    if ex:
        ex_url = base + ex.filename
        ex_path = _save_text(settings, cik, f.accession, "ex99_1.txt",
                             sec.get_text(ex_url)).as_posix()
    # Paths stored with forward slashes: they work on Windows and in the Linux container.
    return Filing(accession=f.accession, cik=cik, form=f.form, filed_at=f.filed,
                  items=",".join(f.items), url=url,
                  raw_path=cache_path(settings.cache_dir, url).as_posix(),
                  text_path=text_path.as_posix(), ex99_url=ex_url, ex99_text_path=ex_path)


def run_filings(settings: Settings, sec: SecClient, engine: Engine,
                today: date | None = None) -> FilingsResult:
    since = (today or date.today()) - timedelta(days=settings.filing_lookback_days)
    res = FilingsResult()
    with Session(engine) as db:
        companies = current_holdings(db)
        known = set(db.scalars(select(Filing.accession)))
    for c in companies:
        if c.cik is None:
            res.skipped_unmatched.append(c.name)
            log.warning("skipping %s: no confirmed CIK (on review list)", c.name)
            continue
        res.companies += 1
        try:
            subs = sec.submissions(c.cik)
        except SecError as e:
            res.failures.append(f"{c.name}: submissions: {e}")
            log.error("%s: could not fetch filing list: %s", c.name, e)
            continue
        recent = [f for f in recent_filings(subs, settings.filing_forms) if f.filed >= since]
        res.per_company[c.ticker or c.name] = len(recent)
        for f in recent:
            if f.accession in known:
                res.already_had += 1
                continue
            try:
                row = fetch_one(settings, sec, c.cik, f)
            except SecError as e:
                res.failures.append(f"{c.name} {f.accession}: {e}")
                log.error("%s %s: download failed: %s", c.name, f.accession, e)
                continue
            has_pr = row.ex99_url is not None  # read before the session closes
            with Session(engine) as db, db.begin():
                db.add(row)
            known.add(f.accession)
            res.filings_saved += 1
            res.with_press_release += has_pr
    return res

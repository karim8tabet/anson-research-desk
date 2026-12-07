"""M3 tests. Fixtures are a real Match Group 8-K (filed 2026-11-02) and its press release."""

import json
from datetime import date
from pathlib import Path

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from desk.config import Settings
from desk.db import Company, Filing, Holding, make_engine
from desk.pipeline.filings import run_filings
from desk.sec.client import RateLimiter, SecClient
from desk.sec.parse import html_to_text, parse_filing_index, press_release, recent_filings

FX = Path(__file__).parent / "fixtures"
ACC = "0000891103-26-000161"
INDEX_HTML = (FX / f"{ACC}-index.html").read_text(encoding="utf-8")
PRIMARY = (FX / "mtch-20261102.htm").read_bytes()
EX991 = (FX / "mtch8-k20261102ex991.htm").read_bytes()
SUBS = json.loads((FX / "match_submissions_subset.json").read_text(encoding="utf-8"))
BASE = "https://www.sec.gov/Archives/edgar/data/891103/000089110326000161/"


def test_recent_filings_reads_8k_items() -> None:
    eks = recent_filings(SUBS, {"8-K"})
    assert [(f.accession, f.items) for f in eks] == [
        (ACC, ("2.02", "7.01", "8.01", "9.01"))]


def test_index_finds_press_release_by_type_not_filename() -> None:
    docs = parse_filing_index(INDEX_HTML)
    assert docs[0].type == "8-K" and docs[0].filename == "mtch-20261102.htm"
    pr = press_release(docs)
    assert pr is not None and pr.filename == "mtch8-k20261102ex991.htm"
    assert {d.type for d in docs} >= {"EX-99.1", "EX-99.2"}


def test_html_to_text_is_readable_and_drops_xbrl_header() -> None:
    text = html_to_text(PRIMARY.decode())
    assert "MATCH GROUP, INC." in text
    assert "Item 2.02" in text
    assert "<" not in text and "dei:" not in text  # no tags, no hidden XBRL facts


def seed_holding(settings: Settings, cik: int | None, cusip: str, name: str) -> None:
    engine = make_engine(settings)
    with Session(engine) as db, db.begin():
        db.add(Company(cusip=cusip, name=name, cik=cik, ticker=None, matched_title=None,
                       match_score=None, needs_review=cik is None, review_reason=None))
        db.add(Holding(report_date=date(2026, 9, 30), cusip=cusip, accession="x",
                       value_usd=61_946_592, shares=1, rank=1 if cik else 2))


def client(settings: Settings, routes: dict[str, bytes]) -> SecClient:
    def handler(req: httpx.Request) -> httpx.Response:
        body = routes.get(str(req.url))
        return httpx.Response(200, content=body) if body is not None else httpx.Response(404)
    return SecClient(settings, limiter=RateLimiter(1000), transport=httpx.MockTransport(handler))


ROUTES = {
    "https://data.sec.gov/submissions/CIK0000891103.json": json.dumps(SUBS).encode(),
    BASE + f"{ACC}-index.html": INDEX_HTML.encode(),
    BASE + "mtch-20261102.htm": PRIMARY,
    BASE + "mtch8-k20261102ex991.htm": EX991,
}


def test_run_filings_saves_text_and_skips_unmatched(settings: Settings) -> None:
    seed_holding(settings, 891103, "57667L107", "Match Group Inc")
    seed_holding(settings, None, "000000000", "Unmatched Co")  # on the review list
    engine = make_engine(settings)
    with client(settings, ROUTES) as sec:
        r = run_filings(settings, sec, engine, today=date(2026, 12, 6))
        again = run_filings(settings, sec, engine, today=date(2026, 12, 6))
    assert (r.filings_saved, r.with_press_release, r.failures) == (1, 1, [])
    assert r.skipped_unmatched == ["Unmatched Co"]
    assert (again.filings_saved, again.already_had) == (0, 1)  # nothing downloaded twice
    with Session(engine) as db:
        f = db.scalars(select(Filing)).one()
    assert f.items == "2.02,7.01,8.01,9.01" and f.filed_at == date(2026, 11, 2)
    assert "Item 2.02" in Path(f.text_path).read_text(encoding="utf-8")
    assert f.ex99_text_path and Path(f.ex99_text_path).exists()
    # Forward slashes only: the same DB is read on Windows and in the Linux container.
    assert "\\" not in f.text_path + f.ex99_text_path + f.raw_path


def test_lookback_window_excludes_old_filings(settings: Settings) -> None:
    seed_holding(settings, 891103, "57667L107", "Match Group Inc")
    with client(settings, ROUTES) as sec:
        r = run_filings(settings, sec, make_engine(settings), today=date(2027, 3, 1))
    assert r.filings_saved == 0  # 2026-11-02 is more than 90 days before 2027-03-01


def test_download_failure_is_logged_not_hidden(settings: Settings) -> None:
    seed_holding(settings, 891103, "57667L107", "Match Group Inc")
    broken = {k: v for k, v in ROUTES.items() if not k.endswith("mtch-20261102.htm")}
    with client(settings, broken) as sec:
        r = run_filings(settings, sec, make_engine(settings), today=date(2026, 12, 6))
    assert r.filings_saved == 0
    assert len(r.failures) == 1 and ACC in r.failures[0] and "404" in r.failures[0]

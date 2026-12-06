"""M2 tests. Fixtures are real EDGAR responses (subsets), saved once; no invented filings."""

import json
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from desk.config import Settings
from desk.db import Company, Holding, make_engine
from desk.pipeline.holdings import TICKERS_URL, latest_13f, run_holdings, top_positions
from desk.pipeline.match import CompanyMatcher, normalize
from desk.sec.client import RateLimiter, SecClient
from desk.sec.parse import InfoTableRow, find_info_table, parse_info_table

FX = Path(__file__).parent / "fixtures"
INFO_XML = (FX / "13f_infotable_0001193125-26-460605.xml").read_bytes()
TICKERS = json.loads((FX / "company_tickers_subset.json").read_text(encoding="utf-8"))
SUBS = json.loads((FX / "anson_submissions_13f_subset.json").read_text(encoding="utf-8"))
# Real file list of the 13F filing folder (from its index.json).
INDEX = {"directory": {"item": [{"name": n} for n in [
    "0001193125-26-460605-index-headers.html", "0001193125-26-460605-index.html",
    "0001193125-26-460605.txt", "60819.xml", "primary_doc.xml"]]}}


def test_parse_info_table_matches_cover_page_totals() -> None:
    rows = parse_info_table(INFO_XML)
    assert len(rows) == 150  # tableEntryTotal on the cover page
    assert sum(r.value_usd for r in rows) == 1_824_108_184  # tableValueTotal
    assert sum(r.put_call == "Call" for r in rows) == 23
    assert sum(r.put_call == "Put" for r in rows) == 15


def test_top_positions_skips_options_and_ranks_by_value() -> None:
    top = top_positions(parse_info_table(INFO_XML), {"Equity", "ADR"}, 15)
    assert len(top) == 15
    assert top[0].issuer == "Five9 Inc" and top[0].value_usd == 85_007_349
    assert [p.value_usd for p in top] == sorted((p.value_usd for p in top), reverse=True)


def row(cusip: str, value: int, put_call: str | None = None, cls: str = "Equity",
        kind: str = "SH") -> InfoTableRow:
    return InfoTableRow("X CORP", cls, cusip, value, 10, kind, put_call)


def test_rows_with_same_cusip_are_summed_and_derivatives_skipped() -> None:
    rows = [row("A", 5), row("A", 7), row("A", 100, put_call="Call"),
            row("B", 50, cls="Warrant"), row("C", 9, kind="PRN"), row("D", 1)]
    top = top_positions(rows, {"Equity"}, 10)
    assert [(p.cusip, p.value_usd, p.shares) for p in top] == [("A", 12, 20), ("D", 1, 10)]


def test_latest_13f_and_same_period_amendments() -> None:
    latest, amends = latest_13f(SUBS)
    assert (latest.accession, str(latest.report_date)) == ("0001193125-26-460605",
                                                           "2026-09-30")
    assert amends == []
    # As of the day the Q1-2026 report was the newest, its 13F-HR/A must be surfaced.
    r = SUBS["filings"]["recent"]
    older = {"filings": {"recent": {k: v[2:] for k, v in r.items()}}}
    latest, amends = latest_13f(older)
    assert str(latest.report_date) == "2026-03-31"
    assert [a.form for a in amends] == ["13F-HR/A"]


def test_find_info_table() -> None:
    assert find_info_table(INDEX) == "60819.xml"


@pytest.fixture
def matcher() -> CompanyMatcher:
    return CompanyMatcher(TICKERS)


def test_normalize_drops_legal_suffixes() -> None:
    assert normalize("LOVESAC CO/THE") == normalize("Lovesac Co") == "LOVESAC"
    assert normalize("Algonquin Power & Utilities Corp") == "ALGONQUIN POWER AND UTILITIES"


@pytest.mark.parametrize("issuer,cik", [
    ("Five9 Inc", 1288847), ("NVIDIA CORP", 1045810), ("LOVESAC CO/THE", 1701758),
    ("Algonquin Power & Utilities Corp", 1174169),  # 3 ticker rows, one CIK
    ("Cantor Equity Partners I Inc", None),  # filled below: exact match beats near "IV"
])
def test_confident_matches(matcher: CompanyMatcher, issuer: str, cik: int | None) -> None:
    m = matcher.match(issuer)
    assert not m.needs_review, m.reason
    if cik:
        assert m.cik == cik
    else:
        assert m.title == "Cantor Equity Partners I, Inc."


def test_ambiguous_name_goes_to_review(matcher: CompanyMatcher) -> None:
    m = matcher.match("Cantor Equity Partners")  # I, IV, V, VI, VII all close
    assert m.needs_review and m.cik is None and "ambiguous" in (m.reason or "")


def test_unknown_name_goes_to_review(matcher: CompanyMatcher) -> None:
    m = matcher.match("Sunshine Silver Mining & Refinin")  # not in the subset
    assert m.needs_review and m.cik is None


def test_run_holdings_end_to_end(settings: Settings) -> None:
    base = "https://www.sec.gov/Archives/edgar/data/1491072/000119312526460605/"
    routes = {
        "https://data.sec.gov/submissions/CIK0001491072.json": json.dumps(SUBS).encode(),
        base + "index.json": json.dumps(INDEX).encode(),
        base + "60819.xml": INFO_XML,
        TICKERS_URL: json.dumps(TICKERS).encode(),
    }
    transport = httpx.MockTransport(lambda req: httpx.Response(200, content=routes[str(req.url)]))
    engine = make_engine(settings)
    with SecClient(settings, limiter=RateLimiter(1000), transport=transport) as sec:
        r = run_holdings(settings, sec, engine)
        run_holdings(settings, sec, engine)  # rerun must not duplicate rows
    with Session(engine) as db:
        holdings = db.scalars(select(Holding).order_by(Holding.rank)).all()
        five9 = db.get(Company, holdings[0].cusip)
        review = db.scalars(select(Company).where(Company.needs_review)).all()
    assert len(holdings) == 15 and r.saved == 15
    assert five9 is not None and five9.cik == 1288847
    # Companies missing from the ticker subset are flagged, never guessed.
    assert len(review) == len(r.review) > 0
    assert all(c.cik is None for c in review)

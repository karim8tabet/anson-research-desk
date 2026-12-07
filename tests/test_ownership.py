"""M11 tests: 13D/13G parsing on real Anson filings, the ownership stage, and /ownership.
Fixtures: Flyte Aviation 13G (new XML), MEI Pharma 13D/A (XML group filing with another
fund), Meihua SC 13G (old free-text HTML) and its index page, and a real subset of
Anson's submissions list."""

import json
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from desk.api import main
from desk.config import Settings
from desk.db import Ownership, make_engine
from desk.pipeline import full
from desk.pipeline.ownership import run_ownership
from desk.sec.client import RateLimiter, SecClient
from desk.sec.parse import (
    html_to_text,
    parse_schedule_text,
    parse_schedule_xml,
    parse_subject_company,
)
from tests.test_filings import seed_holding

FX = Path(__file__).parent / "fixtures"
FLYTE = (FX / "schedule13g_flyte.xml").read_bytes()
MEI = (FX / "schedule13d_mei.xml").read_bytes()
OLD = (FX / "sc13g_old.htm").read_text(encoding="utf-8")
OLD_INDEX = (FX / "sc13g_old-index.html").read_text(encoding="utf-8")
SUBS = json.loads((FX / "anson_submissions_ownership_subset.json").read_text(encoding="utf-8"))
ARCH = "https://www.sec.gov/Archives/edgar/data/1491072/"


# --- parsers ------------------------------------------------------------------------------

def test_new_13g_xml_is_read_exactly() -> None:
    s = parse_schedule_xml(FLYTE)
    assert (s.issuer_name, s.issuer_cik, s.cusip) == ("Flyte Aviation, Inc.", 1716621,
                                                       "74933X708")
    assert (s.stake_pct, s.shares, s.event_date) == (6.0, 1_261_874, date(2026, 9, 30))
    assert s.note is None


def test_group_13d_uses_ansons_own_row_not_partners() -> None:
    s = parse_schedule_xml(MEI)
    assert (s.issuer_name, s.issuer_cik, s.cusip) == ("MEI Pharma, Inc.", 1262104, "55279B202")
    # 15 reporting persons, incl. Cable Car / Funicular (0.1%); Anson Funds Management: 3.7%
    assert (s.stake_pct, s.shares, s.event_date) == (3.7, 1_093_188, date(2025, 7, 22))


def test_old_text_13g_by_pattern() -> None:
    s = parse_schedule_text(html_to_text(OLD))
    assert (s.stake_pct, s.cusip, s.event_date) == (9.5, "G5966G108", date(2024, 9, 30))
    assert s.note is None


def test_old_text_without_the_pattern_is_left_blank() -> None:
    s = parse_schedule_text("Some unusual layout. Ownership is described in Item 4.")
    assert s.stake_pct is None and s.note and "not parsed" in s.note


def test_subject_company_from_index_page() -> None:
    assert parse_subject_company(OLD_INDEX) == (
        "Meihua International Medical Technologies Co., Ltd.", 1835615)


# --- stage --------------------------------------------------------------------------------

ROUTES = {
    "https://data.sec.gov/submissions/CIK0001491072.json": json.dumps(SUBS).encode(),
    ARCH + "000119312526462764/primary_doc.xml": FLYTE,
    ARCH + "000092189525002023/primary_doc.xml": MEI,
    ARCH + "000119312524258883/d865645dsc13g.htm": OLD.encode(),
    ARCH + "000119312524258883/0001193125-24-258883-index.html": OLD_INDEX.encode(),
    # 0001193125-26-462743 is deliberately missing: a 404 that must be reported
}


def sec_client(settings: Settings) -> SecClient:
    def handler(req: httpx.Request) -> httpx.Response:
        body = ROUTES.get(str(req.url))
        return httpx.Response(200, content=body) if body is not None else httpx.Response(404)
    return SecClient(settings, limiter=RateLimiter(1000), transport=httpx.MockTransport(handler))


def test_stage_stores_parses_and_reports_failures(settings: Settings) -> None:
    engine = make_engine(settings)
    with sec_client(settings) as sec:
        r = run_ownership(settings, sec, engine)
        again = run_ownership(settings, sec, engine)
    assert (r.saved, r.xml, r.text, r.text_parsed) == (3, 2, 1, 1)
    assert len(r.failures) == 1 and "0001193125-26-462743" in r.failures[0]
    assert (again.saved, again.already_had) == (0, 3)  # failed one is retried, others skipped
    with Session(engine) as db:
        rows = {o.accession: o for o in db.scalars(select(Ownership))}
    old = rows["0001193125-24-258883"]
    assert (old.source, old.issuer_name, old.issuer_cik, old.stake_pct) == (
        "text", "Meihua International Medical Technologies Co., Ltd.", 1835615, 9.5)
    assert old.url == ARCH + "000119312524258883/d865645dsc13g.htm"
    flyte = rows["0001193125-26-462764"]
    assert (flyte.form, flyte.source, flyte.filed_at) == ("SCHEDULE 13G", "xml",
                                                          date(2026, 11, 16))
    assert flyte.url.endswith("xslSCHEDULE_13G_X02/primary_doc.xml")  # readable version


# --- API and pipeline -----------------------------------------------------------------------

@pytest.fixture
def client(settings: Settings) -> Any:
    seed_holding(settings, 1716621, "74933X708", "Flyte Aviation Inc")
    engine = make_engine(settings)
    with sec_client(settings) as sec:
        run_ownership(settings, sec, engine)

    def db_override() -> Any:
        with Session(engine) as db:
            yield db

    main.app.dependency_overrides[main.get_db] = db_override
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def test_ownership_latest_per_issuer(client: TestClient) -> None:
    rows = client.get("/ownership").json()
    by = {r["issuer_name"]: r for r in rows}
    assert len(rows) == 3
    assert by["Flyte Aviation, Inc."]["status"] == "5% or more"
    assert by["Flyte Aviation, Inc."]["in_holdings"] is True
    assert by["Flyte Aviation, Inc."]["kind"] == "13G passive"
    assert by["MEI Pharma, Inc."]["status"] == "below 5% (exit)"
    assert by["MEI Pharma, Inc."]["kind"] == "13D active"
    assert by["MEI Pharma, Inc."]["in_holdings"] is False
    assert rows[0]["filed_at"] >= rows[-1]["filed_at"]  # newest first


def test_ownership_all_and_bad_view(client: TestClient) -> None:
    assert len(client.get("/ownership", params={"view": "all"}).json()) == 3
    assert client.get("/ownership", params={"view": "some"}).status_code == 422


def test_run_all_runs_ownership(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    class R:
        def __getattr__(self, _: str) -> Any:
            return []

    for name in ("run_holdings", "run_filings", "run_analyze", "run_sentiment",
                 "index_filings"):
        monkeypatch.setattr(full, name, lambda *a: R())
    monkeypatch.setattr(full, "get_llm", lambda s: None)
    calls: list[int] = []
    monkeypatch.setattr(full, "run_ownership", lambda *a: calls.append(1) or R())
    summary = full.run_all(settings, make_engine(settings))
    assert calls == [1] and "ownership" in summary

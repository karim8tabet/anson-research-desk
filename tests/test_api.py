"""M7: one or more tests per endpoint, against a temp database seeded with the real
Match Group 8-K fixture (text) and a scripted analysis of it."""

import threading
from collections.abc import Iterator
from datetime import date, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from desk.api import main
from desk.config import Settings
from desk.db import Event, FieldRow, Holding, Run, Sentiment, make_engine
from tests.test_analyze import ACC, REAL_QUOTE, seed

CIK = 891103


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    seed(settings)  # company (Match Group) + filing + text files
    engine = make_engine(settings)
    with Session(engine) as db, db.begin():
        db.add(Holding(report_date=date(2026, 9, 30), cusip="57667L107",
                       accession="0001193125-26-460605", value_usd=61_946_592,
                       shares=1_000, rank=4))
        db.add(Event(accession=ACC, rule_label="Results of operations",
                     rule_type="Earnings/Guidance", event_type="Earnings/Guidance",
                     summary="Match Group reported Q3 results and declared a dividend.",
                     tone_llm="positive", tone_reason="Dividend declared.",
                     tone_quote=REAL_QUOTE, tone_quote_verified=True, verified=False,
                     prompt_version="v3"))
        db.add_all([
            FieldRow(accession=ACC, name="dividend", value="$0.20 per share", quote=REAL_QUOTE,
                     quote_score=100.0, numbers_ok=True, verified=True),
            FieldRow(accession=ACC, name="revenue", value="$900 million", quote="made up",
                     quote_score=40.0, numbers_ok=False, verified=False)])
        db.add(Sentiment(accession=ACC, finbert_score=0.07, finbert_label="neutral",
                         sentences=52, source="press release", disagrees=True))
        db.add(Run(stage="analyze", started_at=datetime(2026, 12, 6, 16, 18),
                   finished_at=datetime(2026, 12, 6, 16, 31), filings_processed=38,
                   llm_calls=38, llm_tokens_in=92641, llm_tokens_out=15862, cost_usd=0.0,
                   errors="0001: one\n0002: two"))

    def db_override() -> Iterator[Session]:
        with Session(engine) as db:
            yield db

    main.app.dependency_overrides[main.get_db] = db_override
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def test_holdings(client: TestClient) -> None:
    r = client.get("/holdings")
    assert r.status_code == 200
    [h] = r.json()
    assert (h["rank"], h["ticker"], h["value_usd"], h["cik"]) == (4, "MTCH", 61_946_592, CIK)
    assert h["events"] == 1 and h["unverified_fields"] == 1
    le = h["latest_event"]
    assert le["event_type"] == "Earnings/Guidance" and le["finbert_label"] == "neutral"
    assert le["sentiment_disagrees"] is True and le["verified"] is False


def test_events_feed_and_filters(client: TestClient) -> None:
    [e] = client.get("/events").json()
    assert e["accession"] == ACC and e["items"] == ["2.02", "7.01", "8.01", "9.01"]
    assert e["company"] == "Match Group Inc" and e["url"]
    assert [(f["name"], f["verified"]) for f in e["fields"]] == [("dividend", True),
                                                                 ("revenue", False)]
    assert REAL_QUOTE in e["fields"][0]["quote"]
    assert len(client.get("/events", params={"type": "Earnings/Guidance"}).json()) == 1
    assert client.get("/events", params={"type": "M&A"}).json() == []
    assert len(client.get("/events", params={"cik": CIK}).json()) == 1
    assert client.get("/events", params={"cik": 1}).json() == []
    assert len(client.get("/events", params={"since": "2026-11-02"}).json()) == 1
    assert client.get("/events", params={"since": "2026-11-03"}).json() == []


def test_events_rejects_bad_input(client: TestClient) -> None:
    assert client.get("/events", params={"since": "yesterday"}).status_code == 422
    assert client.get("/events", params={"limit": 0}).status_code == 422


def test_company_timeline(client: TestClient) -> None:
    c = client.get(f"/companies/{CIK}").json()
    assert c["name"] == "Match Group Inc" and c["holding"]["rank"] == 4
    assert [e["accession"] for e in c["events"]] == [ACC]
    assert client.get("/companies/1").status_code == 404


def test_runs(client: TestClient) -> None:
    [r] = client.get("/runs").json()
    assert (r["filings_processed"], r["llm_tokens_in"]) == (38, 92641)
    assert r["errors"] == ["0001: one", "0002: two"]


def test_pipeline_trigger_runs_once_at_a_time(client: TestClient,
                                              monkeypatch: pytest.MonkeyPatch,
                                              settings: Settings) -> None:
    release = threading.Event()
    calls: list[int] = []

    def fake_run_all(s: Settings, engine: Any) -> dict[str, Any]:
        calls.append(1)
        release.wait(5)
        return {"ok": True}

    monkeypatch.setattr(main.full, "run_all", fake_run_all)
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(main, "get_engine", lambda: make_engine(settings))
    r = client.post("/pipeline/run")
    assert r.status_code == 202 and r.json()["running"] is True
    assert client.post("/pipeline/run").status_code == 409  # second click while running
    release.set()
    for _ in range(100):
        if not client.get("/pipeline/status").json()["running"]:
            break
        threading.Event().wait(0.02)
    st = client.get("/pipeline/status").json()
    assert st["running"] is False and st["last_summary"] == {"ok": True}
    assert len(calls) == 1


def test_pipeline_failure_is_reported(client: TestClient, monkeypatch: pytest.MonkeyPatch,
                                      settings: Settings) -> None:
    def boom(s: Settings, engine: Any) -> dict[str, Any]:
        raise RuntimeError("SEC down")

    monkeypatch.setattr(main.full, "run_all", boom)
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(main, "get_engine", lambda: make_engine(settings))
    client.post("/pipeline/run")
    for _ in range(100):
        st = client.get("/pipeline/status").json()
        if not st["running"]:
            break
        threading.Event().wait(0.02)
    assert st["last_error"] == "RuntimeError: SEC down"

"""M9: Morning Brief window, content, HTML and API. Reuses the M7 API fixture (real Match
Group 8-K filed Monday 2026-11-02, one verified and one unverified field, a disagreement)."""

from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from desk.api import main
from desk.brief import build_brief, render_html, save_brief, window_for
from desk.config import Settings
from desk.db import make_engine
from desk.pipeline import full
from tests.test_analyze import ACC, REAL_QUOTE
from tests.test_api import client  # noqa: F401  (pytest fixture)


@pytest.mark.parametrize(("day", "start"), [
    (date(2026, 11, 2), date(2026, 10, 30)),  # Monday -> since Friday
    (date(2026, 11, 3), date(2026, 11, 2)),   # Tuesday -> since Monday
    (date(2026, 11, 8), date(2026, 11, 6)),   # Sunday -> since Friday
])
def test_window_is_since_previous_business_day(day: date, start: date) -> None:
    assert window_for(day) == (start, day)


def test_build_brief(client: TestClient, settings: Settings) -> None:  # noqa: F811
    with Session(make_engine(settings)) as db:
        b = build_brief(db, date(2026, 11, 3))
        empty = build_brief(db, date(2026, 11, 5))  # window 11-04..11-05: nothing filed
    assert b.events_count == 1 and b.by_type == {"Earnings/Guidance": 1}
    [c] = b.companies
    assert (c.rank, c.ticker, c.events[0].accession) == (4, "MTCH", ACC)
    reasons = [a.reason for a in b.attention]
    assert any("revenue" in r for r in reasons)  # the unverified field
    assert any("FinBERT says neutral" in r for r in reasons)  # the disagreement
    assert b.quiet == [] and b.last_run is not None
    assert empty.events_count == 0 and empty.companies == [] and empty.quiet == ["MTCH"]


def test_html_shows_only_verified_fields_and_escapes(client: TestClient,  # noqa: F811
                                                     settings: Settings) -> None:
    with Session(make_engine(settings)) as db:
        b = build_brief(db, date(2026, 11, 3))
    b.companies[0].events[0].summary = "<script>alert(1)</script>"
    page = render_html(b)
    assert "$0.20 per share" in page and REAL_QUOTE[:40] in page
    assert "$900 million" not in page  # unverified value left out
    assert "1 unverified field(s) left out" in page
    assert "<script>" not in page and "&lt;script&gt;" in page


def test_save_brief_writes_json_and_html(client: TestClient, settings: Settings,  # noqa: F811
                                         tmp_path: Path) -> None:
    with Session(make_engine(settings)) as db:
        path = save_brief(db, date(2026, 11, 3), tmp_path)
    assert path == tmp_path / "2026-11-03.html" and path.exists()
    assert (tmp_path / "2026-11-03.json").read_text(encoding="utf-8").count(ACC) >= 1


def test_brief_endpoint(client: TestClient) -> None:  # noqa: F811
    j = client.get("/brief", params={"date": "2026-11-03"}).json()
    assert j["day"] == "2026-11-03" and j["window_start"] == "2026-11-02"
    assert j["events_count"] == 1 and len(j["attention"]) == 2
    r = client.get("/brief", params={"date": "2026-11-03", "format": "html"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert "Morning Brief - 2026-11-03" in r.text
    assert client.get("/brief", params={"date": "soon"}).status_code == 422
    assert client.get("/brief", params={"format": "pdf"}).status_code == 422


def test_scheduler_starts_only_when_enabled(monkeypatch: pytest.MonkeyPatch,
                                            settings: Settings) -> None:
    jobs: list[Any] = []

    class FakeScheduler:
        def __init__(self, timezone: str) -> None:
            self.tz = timezone

        def add_job(self, fn: Any, trigger: Any) -> None:
            jobs.append((fn, str(trigger)))

        def start(self) -> None:
            pass

        def shutdown(self, wait: bool) -> None:
            pass

    monkeypatch.setattr(main, "BackgroundScheduler", FakeScheduler)
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    with TestClient(main.app):
        pass
    assert jobs == []  # off by default
    on = settings.model_copy(update={"schedule_enabled": True, "schedule_time": "06:30"})
    monkeypatch.setattr(main, "get_settings", lambda: on)
    with TestClient(main.app):
        pass
    [(fn, trigger)] = jobs
    assert fn is main.start_pipeline_run  # same lock as the button
    assert "day_of_week='mon-fri'" in trigger and "hour='6'" in trigger
    assert "minute='30'" in trigger


def test_run_all_saves_brief(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    class R:
        def __getattr__(self, _: str) -> Any:
            return []

    for name in ("run_holdings", "run_filings", "run_ownership"):
        monkeypatch.setattr(full, name, lambda *a: R())
    monkeypatch.setattr(full, "run_analyze", lambda *a: R())
    monkeypatch.setattr(full, "run_sentiment", lambda *a: R())
    monkeypatch.setattr(full, "get_llm", lambda s: None)
    summary = full.run_all(settings, make_engine(settings))
    assert Path(summary["brief"]).exists()
    assert Path(summary["brief"]).parent == settings.data_dir / "briefs"

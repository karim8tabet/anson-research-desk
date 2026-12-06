"""M4 tests: rules, prompt building, quote verification, and the analyze stage end to end.
Filing text is the real Match Group 8-K fixture; LLM replies are scripted via a fake SDK."""

import json
from datetime import date
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from desk.config import Settings
from desk.db import Company, Event, FieldRow, Filing, Run, make_engine
from desk.llm import GroqClient
from desk.pipeline.analyze import run_analyze
from desk.pipeline.classify import baseline, build_user_prompt
from desk.pipeline.verify import check_field, normalize, numbers
from desk.sec.parse import html_to_text
from tests.test_llm import FakeSDK, rate_limit

FX = Path(__file__).parent / "fixtures"
PRIMARY = html_to_text((FX / "mtch-20261102.htm").read_text(encoding="utf-8"))
EX991 = html_to_text((FX / "mtch8-k20261102ex991.htm").read_text(encoding="utf-8"))
DOC = normalize(PRIMARY + "\n" + EX991)
REAL_QUOTE = ("Match Group announced that its Board of Directors declared a cash dividend of "
              "$0.20 per share of its outstanding common stock")


# --- rules ----------------------------------------------------------------------------

def test_baseline_uses_most_specific_item() -> None:
    assert baseline(["2.02", "7.01", "8.01", "9.01"]) == ("Results of operations",
                                                          "Earnings/Guidance")
    assert baseline(["1.01", "2.01", "9.01"])[1] == "M&A"  # completed deal beats agreement
    assert baseline(["9.01"]) == ("Exhibits only", "Other")
    assert baseline([]) == ("No item codes", "Other")  # 6-Ks have no item codes


def test_prompt_skips_cover_page_and_signatures() -> None:
    p = build_user_prompt("8-K", ["2.02", "8.01"], "Match Group", PRIMARY, EX991, 6000, 8000)
    assert "Item 2.02" in p and "dividend of $0.20" in p
    assert "Washington, DC" not in p  # cover page cut
    assert "Pursuant to the requirements" not in p  # signature block cut
    assert "2.02 (Results of operations)" in p


# --- verification ---------------------------------------------------------------------

def test_numbers_ignore_commas_and_symbols() -> None:
    assert numbers("$1,250.5 million") == {"1250.5"}
    assert numbers("on January 21, 2027.") == {"21", "2027"}


def test_real_quote_is_verified_even_across_line_breaks() -> None:
    c = check_field("$0.20 per share", REAL_QUOTE, DOC)
    assert c.verified and c.quote_score == 100.0
    # the press release breaks this sentence over two lines; normalization handles it
    c2 = check_field("$0.20", "declared a cash dividend of $0.20 per share of the company's "
                     "common stock", DOC)
    assert c2.verified


def test_curly_quotes_match_straight_quotes() -> None:
    assert check_field("", 'Match Group, Inc. ("Match Group") published a press release',
                       DOC).verified


def test_value_number_missing_from_quote_is_unverified() -> None:
    c = check_field("$0.25 per share", REAL_QUOTE, DOC)
    assert c.quote_score == 100.0 and not c.numbers_ok and not c.verified


def test_invented_quote_is_unverified() -> None:
    c = check_field("$1 billion", "Match Group agreed to be acquired for $1 billion in cash", DOC)
    assert not c.verified and c.quote_score < 90


def test_stitched_quote_needs_every_piece() -> None:
    real = "declared a cash dividend of $0.20 per share"
    assert check_field("", real + " ... payable on January 21, 2027", DOC).verified
    assert not check_field("", real + " ... to repurchase $5 billion of shares", DOC).verified


def test_empty_quote_is_unverified() -> None:
    assert not check_field("x", "  ", DOC).verified


# --- analyze stage --------------------------------------------------------------------

ACC = "0000891103-26-000161"


def seed(settings: Settings) -> None:
    d = settings.data_dir / "text" / "891103" / ACC
    d.mkdir(parents=True)
    (d / "primary.txt").write_text(PRIMARY, encoding="utf-8")
    (d / "ex99_1.txt").write_text(EX991, encoding="utf-8")
    with Session(make_engine(settings)) as db, db.begin():
        db.add(Company(cusip="57667L107", name="Match Group Inc", cik=891103, ticker="MTCH",
                       matched_title="Match Group, Inc.", match_score=100.0,
                       needs_review=False, review_reason=None))
        db.add(Filing(accession=ACC, cik=891103, form="8-K", filed_at=date(2026, 11, 2),
                      items="2.02,7.01,8.01,9.01", url="u", raw_path="r",
                      text_path=str(d / "primary.txt"), ex99_url="e",
                      ex99_text_path=str(d / "ex99_1.txt")))


def reply(fields: list[dict[str, str]]) -> str:
    return json.dumps({
        "event_type": "Earnings/Guidance",
        "summary": "Match Group reported Q3 2026 results and declared a dividend.",
        "fields": fields, "tone": "positive", "tone_reason": "A dividend was declared.",
        "tone_quote": REAL_QUOTE})


def test_analyze_stores_event_fields_and_run(settings: Settings) -> None:
    seed(settings)
    engine = make_engine(settings)
    sdk = FakeSDK([reply([
        {"name": "dividend", "value": "$0.20 per share", "quote": REAL_QUOTE},
        {"name": "revenue", "value": "$900 million", "quote": "Revenue grew to $900 million"},
        {"name": "premium", "value": "N/A", "quote": ""},  # a blank, not a fact: dropped
    ])])
    llm = GroqClient(settings, sdk=sdk, sleep=lambda s: None)
    r = run_analyze(settings, llm, engine)
    again = run_analyze(settings, llm, engine)  # nothing left: no second LLM call
    assert (r.processed, r.fields, r.fields_verified, r.errors) == (1, 2, 1, [])
    assert (again.processed, again.already_done, len(sdk.calls)) == (0, 1, 1)
    with Session(engine) as db:
        e = db.get_one(Event, ACC)
        fs = {f.name: f for f in db.scalars(select(FieldRow))}
        run = db.get_one(Run, r.run_id)
    assert (e.rule_type, e.event_type, e.tone_llm) == ("Earnings/Guidance",
                                                       "Earnings/Guidance", "positive")
    assert e.tone_quote_verified
    assert not e.verified  # one field failed, so the event is not fully verified
    assert fs["dividend"].verified and not fs["revenue"].verified  # invented quote caught
    assert (run.filings_processed, run.llm_calls, run.llm_tokens_in) == (1, 1, 10)
    assert run.finished_at is not None


def test_daily_limit_stops_run_and_is_recorded(settings: Settings) -> None:
    seed(settings)
    engine = make_engine(settings)
    llm = GroqClient(settings, sdk=FakeSDK([rate_limit("7200")]), sleep=lambda s: None)
    r = run_analyze(settings, llm, engine)
    assert r.processed == 0 and r.stopped_early
    with Session(engine) as db:
        assert db.scalars(select(Event)).first() is None  # nothing half-written
        assert "7200" in db.get_one(Run, r.run_id).errors

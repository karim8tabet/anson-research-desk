"""M5 tests. Sentence splitting uses the real Match Group press release; FinBERT itself is
replaced by a scripted classifier so tests run fast and offline (the live run uses FinBERT)."""

from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from desk.config import Settings
from desk.db import Event, Sentiment, make_engine
from desk.pipeline.sentiment import aggregate, run_sentiment, split_sentences, to_label
from desk.sec.parse import html_to_text
from tests.test_analyze import ACC, seed

FX = Path(__file__).parent / "fixtures"
EX991 = html_to_text((FX / "mtch8-k20261102ex991.htm").read_text(encoding="utf-8"))


def test_split_keeps_prose_and_drops_boilerplate() -> None:
    assert "forward-looking" in EX991.lower()  # the release does contain boilerplate
    ss = split_sentences(EX991, 150)
    assert len(ss) > 20
    assert not any("forward-looking" in s.lower() for s in ss)
    assert any("better user experiences will drive better business results" in s for s in ss)
    assert all(len(s) >= 40 and len(s.split()) >= 6 for s in ss)


def test_split_joins_lines_broken_mid_sentence() -> None:
    text = "The Board has declared a cash dividend of $0.20 per share of the company's\n" \
           "common stock payable in January."
    assert split_sentences(text, 10) == [text.replace("\n", " ")]


def test_split_skips_table_rows_and_respects_cap() -> None:
    assert split_sentences("Revenue 1,234.5 2,345.6 3,456.7 4,567.8 5,678.9 6,789.0", 10) == []
    many = " ".join(f"Sentence number {i} says the company did something today." for i in
                    range(50))
    assert len(split_sentences(many, 7)) == 7


def test_aggregate_and_label() -> None:
    probs = [{"positive": 0.9, "negative": 0.05, "neutral": 0.05},
             {"positive": 0.1, "negative": 0.8, "neutral": 0.1},
             {"positive": 0.0, "negative": 0.0, "neutral": 1.0}]
    assert aggregate(probs) == pytest.approx((0.85 - 0.7 + 0.0) / 3)
    assert aggregate([]) == 0.0
    assert [to_label(x, 0.1) for x in (0.3, 0.05, -0.05, -0.3)] == [
        "positive", "neutral", "neutral", "negative"]


def add_event(settings: Settings, tone: str) -> None:
    with Session(make_engine(settings)) as db, db.begin():
        db.add(Event(accession=ACC, rule_label="r", rule_type="Earnings/Guidance",
                     event_type="Earnings/Guidance", summary="s", tone_llm=tone,
                     tone_reason="r", tone_quote="q", tone_quote_verified=True,
                     verified=True, prompt_version="v3"))


def always(probs: dict[str, float]):  # type: ignore[no-untyped-def]
    calls: list[int] = []

    def clf(sentences: list[str]) -> list[dict[str, float]]:
        calls.append(len(sentences))
        return [probs] * len(sentences)
    return clf, calls


def test_run_sentiment_flags_disagreement(settings: Settings) -> None:
    seed(settings)
    add_event(settings, tone="positive")
    clf, calls = always({"positive": 0.1, "negative": 0.7, "neutral": 0.2})
    engine = make_engine(settings)
    r = run_sentiment(settings, engine, classifier=clf)
    again = run_sentiment(settings, engine, classifier=clf)
    assert (r.processed, r.disagreements) == (1, 1)
    assert (again.processed, again.already_done, len(calls)) == (0, 1, 1)  # not rescored
    with Session(engine) as db:
        st = db.scalars(select(Sentiment)).one()
    assert st.finbert_label == "negative" and st.finbert_score == pytest.approx(-0.6)
    assert st.source == "press release" and st.disagrees
    assert st.sentences == len(split_sentences(EX991, settings.finbert_max_sentences))


def test_run_sentiment_agreement_is_not_flagged(settings: Settings) -> None:
    seed(settings)
    add_event(settings, tone="positive")
    clf, _ = always({"positive": 0.8, "negative": 0.1, "neutral": 0.1})
    r = run_sentiment(settings, make_engine(settings), classifier=clf)
    assert (r.processed, r.disagreements) == (1, 0)

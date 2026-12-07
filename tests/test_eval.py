"""M12 evaluation: label-free metrics, the Ask question set and label accuracy, on the seeded
Match Group database (one event: one verified and one unverified field, a disagreement)."""

import json
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from desk.config import Settings
from desk.db import make_engine
from desk.llm import GroqClient
from eval.run import AskCase, ask_eval, label_accuracy, pipeline_metrics, render
from tests.test_analyze import ACC, REAL_QUOTE
from tests.test_api import client  # noqa: F401  (pytest fixture)
from tests.test_ask import fake_embed
from tests.test_llm import FakeSDK


def test_pipeline_metrics(client: TestClient, settings: Settings) -> None:  # noqa: F811
    with Session(make_engine(settings)) as db:
        m = pipeline_metrics(db)
    assert (m.events, m.fields, m.fields_verified, m.events_fully_verified) == (1, 2, 1, 0)
    assert (m.tone_quotes_verified, m.rule_comparable, m.rule_agree) == (1, 1, 1)
    assert (m.sentiment_scored, m.sentiment_agree) == (1, 0)
    assert (m.llm_calls, m.tokens_in, m.tokens_out, m.cost_usd) == (38, 92641, 15862, 0.0)
    assert "| Fields with a verified quote | 1/2 (50%) |" in render(m, None, None)


def test_ask_eval_scores_answers_and_refusals(settings: Settings) -> None:
    from desk.ask import FilingIndex, index_filings
    from tests.test_analyze import seed

    seed(settings)
    idx = FilingIndex(settings.data_dir / "chroma", embed=fake_embed)
    index_filings(settings, make_engine(settings), idx)
    replies = [
        {"found": True, "answer": "A $0.20 per share dividend.",
         "citations": [{"accession": ACC, "quote": REAL_QUOTE}]},
        {"found": True, "answer": "Revenue was $5 billion.",  # wrong: should have refused
         "citations": [{"accession": ACC, "quote": "made up"}]},
    ]
    llm = GroqClient(settings, sdk=FakeSDK([json.dumps(r) for r in replies]),
                     sleep=lambda s: None)
    cases = [AskCase("What dividend did Match declare?", None, "0.20"),
             AskCase("What was Anson's return?", None, None)]
    results = ask_eval(settings, llm, idx, cases)
    assert [r.correct for r in results] == [True, False]
    assert (results[0].citations, results[0].verified) == (1, 1)
    assert (results[1].citations, results[1].verified) == (1, 0)


def test_label_accuracy(client: TestClient, settings: Settings) -> None:  # noqa: F811
    labels: list[dict[str, Any]] = [
        {"accession": ACC, "event_type": "Earnings/Guidance",
         "fields": {"dividend": "$0.20 per share", "revenue": "$864 million"}},
        {"accession": "0000000000-00-000000", "event_type": "M&A", "fields": {}},  # not in DB
    ]
    with Session(make_engine(settings)) as db:
        acc = label_accuracy(db, labels)
        none = label_accuracy(db, [])
    assert (acc.filings, acc.missing, acc.type_correct) == (1, 1, 1)
    assert (acc.fields, acc.fields_correct) == (2, 1)  # revenue value differs
    assert none is None

"""M10 tests: chunking, the Chroma index, retrieval, cited answers and the refusal rule.
Filing text is the real Match Group 8-K fixture. Embeddings come from a tiny word-hash
function instead of the real model, so tests need no download; LLM replies are scripted."""

import json
import math
import re
import zlib
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from desk.api import main
from desk.ask import NOT_FOUND, FilingIndex, answer_question, chunk_text, index_filings
from desk.config import Settings
from desk.db import make_engine
from desk.llm import GroqClient
from desk.pipeline import full
from tests.test_analyze import ACC, REAL_QUOTE, seed
from tests.test_llm import FakeSDK, rate_limit


def fake_embed(texts: list[str]) -> list[list[float]]:
    """Bag of words hashed into 256 slots: texts sharing words end up close together."""
    out = []
    for t in texts:
        v = [0.0] * 256
        for w in re.findall(r"[a-z]+", t.lower()):
            v[zlib.crc32(w.encode()) % 256] += 1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        out.append([x / n for x in v])
    return out


@pytest.fixture
def index(settings: Settings) -> FilingIndex:
    seed(settings)
    idx = FilingIndex(settings.data_dir / "chroma", embed=fake_embed)
    index_filings(settings, make_engine(settings), idx)
    return idx


def llm_reply(settings: Settings, payload: dict[str, Any]) -> tuple[GroqClient, FakeSDK]:
    sdk = FakeSDK([json.dumps(payload)])
    return GroqClient(settings, sdk=sdk, sleep=lambda s: None), sdk


# --- chunking ---------------------------------------------------------------------------

def test_chunks_fit_the_embedding_window_with_overlap() -> None:
    # all-MiniLM-L6-v2 reads only ~256 tokens (~190 words); anything longer is cut off
    # and can never be found, so chunks are 180 words with a 30-word overlap.
    words = [f"w{i}" for i in range(600)]
    chunks = chunk_text(" ".join(words))
    assert [len(c.split()) for c in chunks] == [180, 180, 180, 150]  # starts 0/150/300/450
    assert chunks[1].split()[:30] == chunks[0].split()[-30:]
    assert chunks[-1].split()[-1] == "w599"  # nothing lost at the end
    assert chunk_text("just a few words") == ["just a few words"]
    assert chunk_text("  \n ") == []


# --- index and retrieval ----------------------------------------------------------------

def test_index_tags_chunks_and_skips_known_filings(settings: Settings,
                                                   index: FilingIndex) -> None:
    n = index.count()
    assert n > 1 and index.indexed_accessions() == {ACC}
    again = index_filings(settings, make_engine(settings), index)
    assert (again.filings, again.already_indexed, index.count()) == (0, 1, n)


def test_retrieve_finds_the_passage_and_filters_by_company(index: FilingIndex) -> None:
    hits = index.query("cash dividend per share declared by the Board", k=3)
    assert hits[0].accession == ACC and "dividend" in hits[0].text.lower()
    assert (hits[0].company, hits[0].ticker, hits[0].cik) == ("Match Group Inc", "MTCH", 891103)
    assert index.query("dividend", k=3, cik=891103)
    assert index.query("dividend", k=3, cik=1) == []


# --- answers ----------------------------------------------------------------------------

def test_answer_with_real_quote_is_verified(settings: Settings, index: FilingIndex) -> None:
    llm, _ = llm_reply(settings, {
        "found": True, "answer": "Match declared a $0.20 per share cash dividend.",
        "citations": [{"accession": ACC, "quote": REAL_QUOTE}]})
    out = answer_question(settings, llm, index, "What dividend did Match declare?")
    assert out.found and out.warning is None
    [c] = out.citations
    assert c.verified and c.company == "Match Group Inc" and c.url == "u"
    assert out.sources and out.sources[0].accession == ACC


def test_invented_quote_is_flagged(settings: Settings, index: FilingIndex) -> None:
    llm, _ = llm_reply(settings, {
        "found": True, "answer": "Revenue was $900 million.",
        "citations": [{"accession": ACC, "quote": "Revenue grew to $900 million"}]})
    out = answer_question(settings, llm, index, "What was revenue?")
    assert not out.citations[0].verified
    assert out.warning and "unverified" in out.warning


def test_citation_outside_retrieved_excerpts_is_unverified(settings: Settings,
                                                           index: FilingIndex) -> None:
    llm, _ = llm_reply(settings, {
        "found": True, "answer": "A dividend.",
        "citations": [{"accession": "0000000000-26-000001", "quote": REAL_QUOTE}]})
    out = answer_question(settings, llm, index, "What dividend did Match declare?")
    assert not out.citations[0].verified and out.warning


def test_not_found_is_stated_plainly(settings: Settings, index: FilingIndex) -> None:
    llm, sdk = llm_reply(settings, {"found": False, "answer": "I think maybe 12%.",
                                    "citations": [{"accession": ACC, "quote": REAL_QUOTE}]})
    out = answer_question(settings, llm, index, "What was Anson Funds' return this year?")
    assert (out.found, out.answer, out.citations) == (False, NOT_FOUND, [])
    assert len(sdk.calls) == 1


def test_empty_index_answers_not_found_without_llm(settings: Settings) -> None:
    llm, sdk = llm_reply(settings, {"found": True, "answer": "x", "citations": []})
    empty = FilingIndex(settings.data_dir / "chroma", embed=fake_embed)
    out = answer_question(settings, llm, empty, "Anything?")
    assert (out.found, out.answer, sdk.calls) == (False, NOT_FOUND, [])


# --- API and pipeline ---------------------------------------------------------------------

@pytest.fixture
def api(settings: Settings, index: FilingIndex) -> Iterator[tuple[TestClient, list[Any]]]:
    replies: list[Any] = []
    main.app.dependency_overrides[main.get_index] = lambda: index
    main.app.dependency_overrides[main.get_ask_llm] = lambda: GroqClient(
        settings, sdk=FakeSDK(replies), sleep=lambda s: None)
    main.app.dependency_overrides[main.get_settings] = lambda: settings
    yield TestClient(main.app), replies
    main.app.dependency_overrides.clear()


def test_ask_endpoint(api: tuple[TestClient, list[Any]]) -> None:
    client, replies = api
    replies.append(json.dumps({"found": True, "answer": "$0.20 per share.",
                               "citations": [{"accession": ACC, "quote": REAL_QUOTE}]}))
    r = client.post("/ask", json={"question": "What dividend did Match declare?",
                                  "cik": 891103})
    assert r.status_code == 200
    j = r.json()
    assert j["found"] and j["citations"][0]["verified"] and j["sources"]
    assert client.post("/ask", json={"question": "?"}).status_code == 422
    assert client.post("/ask", json={"question": "x" * 501}).status_code == 422


def test_ask_endpoint_reports_rate_limit(api: tuple[TestClient, list[Any]]) -> None:
    client, replies = api
    replies.append(rate_limit("7200"))
    r = client.post("/ask", json={"question": "What dividend did Match declare?"})
    assert r.status_code == 503 and "rate limit" in r.json()["detail"]


def test_run_all_indexes_new_filings(monkeypatch: pytest.MonkeyPatch,
                                     settings: Settings) -> None:
    class R:
        def __getattr__(self, _: str) -> Any:
            return []

    for name in ("run_holdings", "run_filings", "run_ownership", "run_analyze", "run_sentiment"):
        monkeypatch.setattr(full, name, lambda *a: R())
    monkeypatch.setattr(full, "get_llm", lambda s: None)
    calls: list[Any] = []
    monkeypatch.setattr(full, "index_filings", lambda s, e, idx: calls.append(idx) or R())
    summary = full.run_all(settings, make_engine(settings))
    assert len(calls) == 1 and "index" in summary

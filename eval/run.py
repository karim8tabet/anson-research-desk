"""Evaluation report: python -m eval.run [--ask]

Without labels, it measures what code can check on its own: quote verification, item-code
rules vs the LLM, FinBERT vs LLM tone, cost per filing, ownership parse rate and (with --ask)
a fixed Ask question set. With eval/labels.json filled in (M6), it also reports accuracy.
Output is a Markdown table, ready to paste into the README."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from desk.ask import FilingIndex, answer_question
from desk.config import Settings, get_settings
from desk.db import Event, FieldRow, Ownership, Run, Sentiment, make_engine
from desk.llm import LLMClient, get_llm
from desk.log import setup_logging
from desk.pipeline.verify import normalize, numbers

HERE = Path(__file__).parent


@dataclass
class Metrics:
    events: int
    fields: int
    fields_verified: int
    events_fully_verified: int
    tone_quotes_verified: int
    rule_comparable: int  # events whose item codes give a type (rule is not "Other")
    rule_agree: int
    sentiment_scored: int
    sentiment_agree: int
    llm_calls: int
    tokens_in: int
    tokens_out: int
    cost_usd: float
    ownership: int
    ownership_text: int
    ownership_text_parsed: int


def pipeline_metrics(db: Session) -> Metrics:
    evs = list(db.scalars(select(Event)))
    fields = list(db.scalars(select(FieldRow)))
    sents = list(db.scalars(select(Sentiment)))
    comparable = [e for e in evs if e.rule_type != "Other"]
    calls, tin, tout, cost = db.execute(select(
        func.coalesce(func.sum(Run.llm_calls), 0), func.coalesce(func.sum(Run.llm_tokens_in), 0),
        func.coalesce(func.sum(Run.llm_tokens_out), 0),
        func.coalesce(func.sum(Run.cost_usd), 0.0)).where(Run.stage == "analyze")).one()
    own = list(db.scalars(select(Ownership)))
    text = [o for o in own if o.source == "text"]
    return Metrics(
        events=len(evs), fields=len(fields), fields_verified=sum(f.verified for f in fields),
        events_fully_verified=sum(e.verified for e in evs),
        tone_quotes_verified=sum(e.tone_quote_verified for e in evs),
        rule_comparable=len(comparable),
        rule_agree=sum(e.rule_type == e.event_type for e in comparable),
        sentiment_scored=len(sents), sentiment_agree=sum(not s.disagrees for s in sents),
        llm_calls=int(calls), tokens_in=int(tin), tokens_out=int(tout), cost_usd=float(cost),
        ownership=len(own), ownership_text=len(text),
        ownership_text_parsed=sum(o.stake_pct is not None for o in text))


# --- Ask question set -----------------------------------------------------------------------

@dataclass
class AskCase:
    question: str
    cik: int | None
    expect: str | None  # text the answer must contain; None = must say "not found"


@dataclass
class AskResult:
    case: AskCase
    found: bool
    answer: str
    correct: bool
    citations: int
    verified: int


def load_cases(path: Path = HERE / "ask_questions.json") -> list[AskCase]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [AskCase(c["question"], c.get("cik"), c.get("expect")) for c in raw]


def ask_eval(settings: Settings, llm: LLMClient, index: FilingIndex,
             cases: list[AskCase]) -> list[AskResult]:
    out = []
    for c in cases:
        a = answer_question(settings, llm, index, c.question, cik=c.cik)
        correct = (not a.found) if c.expect is None else (a.found and c.expect in a.answer)
        out.append(AskResult(c, a.found, a.answer, correct, len(a.citations),
                             sum(x.verified for x in a.citations)))
    return out


# --- accuracy against hand labels (M6) ---------------------------------------------------------

@dataclass
class Accuracy:
    filings: int  # labelled filings found in the DB
    missing: int  # labelled filings not in the DB
    type_correct: int
    fields: int
    fields_correct: int


def _same(label: str, got: str) -> bool:
    """Numbers must match when the label has any (formats differ: $325.0M vs $325 million);
    otherwise the normalized text must match."""
    if numbers(label):
        return numbers(label) == numbers(got)
    return normalize(label) == normalize(got)


def label_accuracy(db: Session, labels: list[dict[str, Any]]) -> Accuracy | None:
    if not labels:
        return None
    acc = Accuracy(0, 0, 0, 0, 0)
    for lab in labels:
        e = db.get(Event, lab["accession"])
        if e is None:
            acc.missing += 1
            continue
        acc.filings += 1
        acc.type_correct += e.event_type == lab["event_type"]
        got = {f.name: f.value for f in db.scalars(
            select(FieldRow).where(FieldRow.accession == lab["accession"]))}
        for name, value in lab.get("fields", {}).items():
            acc.fields += 1
            acc.fields_correct += name in got and _same(value, got[name])
    return acc


# --- report ---------------------------------------------------------------------------------------

def _pct(n: int, d: int) -> str:
    return f"{n}/{d} ({n / d:.0%})" if d else "n/a"


def render(m: Metrics, ask: list[AskResult] | None, acc: Accuracy | None) -> str:
    per = m.llm_calls or 1
    rows = [
        ("Events analyzed", str(m.events)),
        ("Fields with a verified quote", _pct(m.fields_verified, m.fields)),
        ("Events with every field verified", _pct(m.events_fully_verified, m.events)),
        ("Tone quotes verified", _pct(m.tone_quotes_verified, m.events)),
        ("LLM type = item-code rule (where the rule applies)",
         _pct(m.rule_agree, m.rule_comparable)),
        ("FinBERT agrees with LLM tone", _pct(m.sentiment_agree, m.sentiment_scored)),
        ("Tokens per filing (in / out)", f"{m.tokens_in // per:,} / {m.tokens_out // per:,}"),
        ("Cost per filing (Groq free tier)", f"${m.cost_usd / per:.4f}"),
        ("Ownership reports (old text: stake found)",
         f"{m.ownership} ({_pct(m.ownership_text_parsed, m.ownership_text)})"),
    ]
    if ask is not None:
        answerable = [r for r in ask if r.case.expect is not None]
        refusals = [r for r in ask if r.case.expect is None]
        rows += [
            ("Ask: correct answers", _pct(sum(r.correct for r in answerable), len(answerable))),
            ("Ask: correct \"not found\"", _pct(sum(r.correct for r in refusals), len(refusals))),
            ("Ask: citations verified", _pct(sum(r.verified for r in ask),
                                             sum(r.citations for r in ask))),
        ]
    if acc is None:
        rows += [("Event-type accuracy", "needs labels (eval/labels.json)"),
                 ("Field accuracy", "needs labels (eval/labels.json)")]
    else:
        rows += [("Event-type accuracy", _pct(acc.type_correct, acc.filings)),
                 ("Field accuracy", _pct(acc.fields_correct, acc.fields))]
    lines = ["| Metric | Result |", "|---|---|"] + [f"| {k} | {v} |" for k, v in rows]
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ask", action="store_true", help="also run the Ask question set (LLM)")
    args = ap.parse_args()
    setup_logging()
    s = get_settings()
    engine = make_engine(s)
    labels = json.loads((HERE / "labels.json").read_text(encoding="utf-8"))
    with Session(engine) as db:
        m = pipeline_metrics(db)
        acc = label_accuracy(db, labels)
    ask = None
    if args.ask:
        ask = ask_eval(s, get_llm(s), FilingIndex(s.data_dir / "chroma"), load_cases())
        for r in ask:
            mark = "OK  " if r.correct else "MISS"
            print(f"{mark} {r.case.question} -> {r.answer} "
                  f"[{r.verified}/{r.citations} citations verified]")
        print()
    print(render(m, ask, acc))


if __name__ == "__main__":
    main()

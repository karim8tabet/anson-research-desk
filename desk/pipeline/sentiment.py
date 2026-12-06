"""M5: FinBERT sentiment on each filing's press release, compared with the LLM's tone.

FinBERT (ProsusAI/finbert) is a small model trained on financial news. It runs locally on
the CPU: no API, no tokens, same answer every time. It scores one sentence at a time, so
the press release is split into sentences and the scores are averaged.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from desk.config import Settings
from desk.db import Event, Filing, Sentiment
from desk.pipeline.classify import filing_body

log = logging.getLogger(__name__)

# Takes sentences, returns per-sentence probabilities {"positive": p, "negative": p, ...}
Classifier = Callable[[list[str]], list[dict[str, float]]]

MODEL = "ProsusAI/finbert"

# Legal boilerplate found in almost every press release. FinBERT reads "risks and
# uncertainties" as negative, which would drag every score down for no reason.
_BOILERPLATE = re.compile(
    r"forward[- ]looking|safe harbor|risks? and uncertainties|undue reliance|"
    r"no obligation to (?:update|revise)|private securities litigation reform act", re.I)


def split_sentences(text: str, max_sentences: int) -> list[str]:
    """Prose sentences only. HTML conversion breaks lines mid-sentence, so single line
    breaks are joined; table rows (mostly numbers) and boilerplate are skipped."""
    paragraphs = re.split(r"\n\s*\n", text)
    out: list[str] = []
    for p in paragraphs:
        p = re.sub(r"\s+", " ", p).strip()
        for s in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"“])", p):
            letters = sum(c.isalpha() for c in s)
            if (40 <= len(s) <= 600 and len(s.split()) >= 6 and letters / len(s) > 0.6
                    and not _BOILERPLATE.search(s)):
                out.append(s)
            if len(out) >= max_sentences:
                return out
    return out


def aggregate(probs: list[dict[str, float]]) -> float:
    """Mean of P(positive) - P(negative) per sentence: -1 (all negative) to +1."""
    if not probs:
        return 0.0
    return sum(p.get("positive", 0.0) - p.get("negative", 0.0) for p in probs) / len(probs)


def to_label(score: float, threshold: float) -> str:
    if score > threshold:
        return "positive"
    if score < -threshold:
        return "negative"
    return "neutral"


def finbert_classifier() -> Classifier:
    """Load FinBERT once (downloads ~440 MB the first time, then cached by Hugging Face)."""
    from transformers import pipeline

    clf = pipeline("text-classification", model=MODEL, top_k=None, device=-1)

    def run(sentences: list[str]) -> list[dict[str, float]]:
        # top_k=None returns every label per sentence: [[{"label", "score"}, ...], ...]
        out = cast(list[list[dict[str, Any]]],
                   clf(sentences, batch_size=16, truncation=True, max_length=512))
        return [{d["label"]: float(d["score"]) for d in row} for row in out]

    return run


@dataclass
class SentimentResult:
    processed: int = 0
    already_done: int = 0
    disagreements: int = 0
    no_text: list[str] = field(default_factory=list)


def run_sentiment(settings: Settings, engine: Engine,
                  classifier: Classifier | None = None) -> SentimentResult:
    res = SentimentResult()
    with Session(engine) as db:
        done = set(db.scalars(select(Sentiment.accession)))
        rows = [(f, e) for f, e in db.execute(
            select(Filing, Event).join(Event, Event.accession == Filing.accession))
            if f.accession not in done]
        db.expunge_all()
    res.already_done = len(done)
    if rows and classifier is None:
        classifier = finbert_classifier()
    for f, e in rows:
        if f.ex99_text_path:
            source, text = "press release", Path(f.ex99_text_path).read_text(encoding="utf-8")
        else:  # no press release: use the filing's own text
            source = "filing"
            text = filing_body(Path(f.text_path).read_text(encoding="utf-8"), 20_000)
        sentences = split_sentences(text, settings.finbert_max_sentences)
        if not sentences:
            res.no_text.append(f.accession)
            log.warning("%s: no prose sentences to score; FinBERT skipped", f.accession)
            continue
        assert classifier is not None
        score = aggregate(classifier(sentences))
        label = to_label(score, settings.finbert_threshold)
        disagrees = label != e.tone_llm
        with Session(engine) as db, db.begin():
            db.add(Sentiment(accession=f.accession, finbert_score=round(score, 3),
                             finbert_label=label, sentences=len(sentences), source=source,
                             disagrees=disagrees))
        res.processed += 1
        res.disagreements += disagrees
        log.info("%s FinBERT %+.2f (%s, %d sentences) vs LLM %s%s", f.accession, score, label,
                 len(sentences), e.tone_llm, "  <- DISAGREE" if disagrees else "")
    return res

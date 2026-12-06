"""M4 step 3: check each LLM quote against the filing text. Pure code, no AI."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

from rapidfuzz import fuzz

_TRANS = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"',
                        "–": "-", "—": "-", "\xa0": " "})


def normalize(s: str) -> str:
    """Lowercase, plain quotes/dashes, single spaces. Line breaks from HTML conversion differ
    from the model's copy, so whitespace must not count against a quote."""
    return re.sub(r"\s+", " ", html.unescape(s).translate(_TRANS)).strip().lower()


_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers(s: str) -> set[str]:
    """Numbers in a string, commas removed: '$1,250.5 million' -> {'1250.5'}."""
    return {n.replace(",", "").rstrip(".") for n in _NUM.findall(s)}


@dataclass(frozen=True)
class Check:
    quote_score: float  # 0-100: how well the quote matches somewhere in the filing
    numbers_ok: bool  # every number in the value also appears in the quote
    verified: bool


def check_field(value: str, quote: str, doc_norm: str, threshold: float = 90.0) -> Check:
    q = normalize(quote)
    if not q:
        return Check(0.0, False, False)
    # A quote stitched together with "..." is only as good as its weakest piece: each piece
    # must appear in the filing on its own.
    pieces = [p for p in re.split(r"\s*(?:\.\.\.|…)\s*", q) if p]
    score = min(100.0 if p in doc_norm else fuzz.partial_ratio(p, doc_norm) for p in pieces)
    nums_ok = numbers(value) <= numbers(quote)
    return Check(round(score, 1), nums_ok, score >= threshold and nums_ok)

"""Map 13F issuer names to SEC CIKs. Conservative: a wrong match is worse than no match,
because every later step (8-Ks, events, sentiment) would be about the wrong company."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from rapidfuzz import fuzz, process

# Legal-form words that differ between 13F names and SEC titles but say nothing about identity.
_SUFFIXES = {
    "INC", "INCORPORATED", "CORP", "CORPORATION", "CO", "COMPANY", "LTD", "LIMITED", "PLC",
    "LP", "LLC", "SA", "NV", "AG", "SE", "THE", "NEW", "DEL", "DE", "COM", "CL", "A",
}


def normalize(name: str) -> str:
    s = name.upper().replace("&", " AND ")
    s = re.sub(r"[^A-Z0-9 ]", " ", s)
    return " ".join(t for t in s.split() if t not in _SUFFIXES)


@dataclass(frozen=True)
class Match:
    cik: int | None
    ticker: str | None
    title: str | None
    score: float | None
    needs_review: bool
    reason: str | None


class CompanyMatcher:
    def __init__(self, company_tickers: dict[str, Any], min_score: float = 92.0,
                 min_gap: float = 3.0) -> None:
        # company_tickers.json lists one row per ticker; keep one row per CIK.
        by_cik: dict[int, tuple[str, str]] = {}
        for row in company_tickers.values():
            by_cik.setdefault(int(row["cik_str"]), (row["ticker"], row["title"]))
        self._ciks = list(by_cik)
        self._info = by_cik
        self._choices = [normalize(by_cik[c][1]) for c in self._ciks]
        self.min_score = min_score
        self.min_gap = min_gap

    def match(self, issuer: str) -> Match:
        q = normalize(issuer)
        hits = process.extract(q, self._choices, scorer=fuzz.token_sort_ratio, limit=5)
        if not hits or hits[0][1] < self.min_score:
            best = f"{self._info[self._ciks[hits[0][2]]][1]} ({hits[0][1]:.0f})" if hits else "-"
            return Match(None, None, None, hits[0][1] if hits else None, True,
                         f"no match >= {self.min_score:.0f}; best: {best}")
        _, top_score, top_i = hits[0]
        exact = [h for h in hits if h[0] == q]
        if len(exact) == 1:  # identical after normalization: not a fuzzy guess
            cik = self._ciks[exact[0][2]]
            return Match(cik, *self._info[cik], 100.0, False, None)
        rivals = [h for h in hits[1:] if top_score - h[1] < self.min_gap]  # other CIKs, close
        cik = self._ciks[top_i]
        ticker, title = self._info[cik]
        if rivals:
            r = self._info[self._ciks[rivals[0][2]]][1]
            return Match(None, None, None, top_score, True,
                         f"ambiguous: {title} ({top_score:.0f}) vs {r} ({rivals[0][1]:.0f})")
        return Match(cik, ticker, title, top_score, False, None)

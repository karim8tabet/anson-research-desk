"""M9: the Morning Brief. Built only from stored, already-checked data: no LLM call, no new
text. Each item is the event summary plus its verified fields, ordered by position size."""

from __future__ import annotations

import html
import logging
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel
from sqlalchemy.orm import Session

from desk.api import queries
from desk.api.schemas import EventOut, RunOut

log = logging.getLogger(__name__)


class BriefCompany(BaseModel):
    rank: int | None  # position size rank in the 13F (None if not a current holding)
    name: str
    ticker: str | None
    cik: int
    value_usd: int | None
    events: list[EventOut]


class AttentionItem(BaseModel):
    accession: str
    ticker: str | None
    company: str
    reason: str


class Brief(BaseModel):
    day: date
    window_start: date
    window_end: date
    generated_at: datetime
    events_count: int
    by_type: dict[str, int]
    attention: list[AttentionItem]
    companies: list[BriefCompany]  # biggest positions first
    quiet: list[str]  # holdings with no filings in the window
    last_run: RunOut | None


def window_for(day: date) -> tuple[date, date]:
    """Filings since the previous business day: Monday's brief covers Friday and the
    weekend, Tuesday's covers Monday."""
    start = day - timedelta(days=1)
    while start.weekday() >= 5:  # Saturday or Sunday
        start -= timedelta(days=1)
    return start, day


def build_brief(db: Session, day: date) -> Brief:
    start, end = window_for(day)
    evs = [e for e in queries.events(db, since=start, limit=10_000) if e.filed_at <= end]
    holdings = queries.holdings(db)
    by_cik = {h.cik: h for h in holdings if h.cik is not None}

    attention = []
    for e in evs:
        bad = [f.name for f in e.fields if not f.verified]
        if bad:
            attention.append(AttentionItem(
                accession=e.accession, ticker=e.ticker, company=e.company,
                reason=f"unverified field(s): {', '.join(bad)} - check the quote before using"))
        if e.sentiment_disagrees:
            attention.append(AttentionItem(
                accession=e.accession, ticker=e.ticker, company=e.company,
                reason=f"LLM says {e.tone_llm}, FinBERT says {e.finbert_label} "
                       f"({e.finbert_score:+.2f})"))

    grouped: dict[int, list[EventOut]] = {}
    for e in evs:
        grouped.setdefault(e.cik, []).append(e)
    companies = []
    for cik, items in grouped.items():
        h = by_cik.get(cik)
        companies.append(BriefCompany(
            rank=h.rank if h else None, name=items[0].company, ticker=items[0].ticker,
            cik=cik, value_usd=h.value_usd if h else None, events=items))
    companies.sort(key=lambda c: c.rank if c.rank is not None else 10_000)

    runs = queries.runs(db, limit=1)
    return Brief(
        day=day, window_start=start, window_end=end, generated_at=datetime.now(),
        events_count=len(evs), by_type=dict(Counter(e.event_type for e in evs)),
        attention=attention, companies=companies,
        quiet=[h.ticker or h.name for h in holdings if h.cik not in grouped],
        last_run=runs[0] if runs else None)


def _e(s: object) -> str:
    return html.escape(str(s))


def render_html(b: Brief) -> str:
    """Standalone HTML (inline CSS) so it can be emailed, saved or printed to PDF."""
    out = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        f"<title>Morning Brief {b.day}</title><style>",
        "body{font:14px/1.45 system-ui,sans-serif;max-width:820px;margin:24px auto;color:#111}",
        "h1{font-size:22px;margin:0}",
        "h2{font-size:16px;margin:22px 0 6px;border-bottom:1px solid #ddd}",
        ".muted{color:#666}",
        ".warn{background:#fffbeb;border-left:3px solid #d97706;padding:6px 10px}",
        "table{border-collapse:collapse}td{padding:2px 10px 2px 0;vertical-align:top}",
        "blockquote{margin:2px 0 6px;color:#444;font-family:Georgia,serif;font-size:13px}",
        "</style></head><body>",
        f"<h1>Morning Brief - {_e(b.day)}</h1>",
        f"<p class='muted'>Filings from {_e(b.window_start)} to {_e(b.window_end)} for Anson's "
        f"top 13F holdings. {b.events_count} event(s). Public SEC data; model output is "
        "checked against the filing but should be reviewed before acting.</p>",
    ]
    if b.by_type:
        out.append("<p>" + " · ".join(f"{_e(t)}: {n}" for t, n in b.by_type.items()) + "</p>")
    if b.attention:
        out.append("<h2>Needs attention</h2>")
        out += [f"<p class='warn'><b>{_e(a.ticker or a.company)}</b> {_e(a.accession)}: "
                f"{_e(a.reason)}</p>" for a in b.attention]
    if not b.companies:
        out.append("<h2>No new filings</h2><p>None of the tracked holdings filed in this "
                   "window.</p>")
    for c in b.companies:
        rank = f"#{c.rank} " if c.rank else ""
        out.append(f"<h2>{rank}{_e(c.name)} ({_e(c.ticker or c.cik)})</h2>")
        for e in c.events:
            finbert = f", FinBERT {e.finbert_score:+.2f}" if e.finbert_score is not None else ""
            out.append(f"<p><b>{_e(e.event_type)}</b> · {_e(e.form)} filed {_e(e.filed_at)} · "
                       f"tone {_e(e.tone_llm)}{finbert} · <a href='{_e(e.url)}'>SEC filing</a>"
                       f"</p><p>{_e(e.summary)}</p>")
            ok = [f for f in e.fields if f.verified]
            if ok:
                out.append("<table>" + "".join(
                    f"<tr><td class='muted'>{_e(f.name.replace('_', ' '))}</td>"
                    f"<td><b>{_e(f.value)}</b><blockquote>&ldquo;{_e(f.quote)}&rdquo;"
                    "</blockquote></td></tr>" for f in ok) + "</table>")
            n_bad = len(e.fields) - len(ok)
            if n_bad:
                out.append(f"<p class='muted'>{n_bad} unverified field(s) left out; see the "
                           "dashboard.</p>")
    if b.quiet:
        out.append(f"<h2>No filings</h2><p class='muted'>{_e(', '.join(b.quiet))}</p>")
    if b.last_run:
        r = b.last_run
        out.append(f"<p class='muted'>Last pipeline run {r.started_at:%Y-%m-%d %H:%M}: "
                   f"{r.filings_processed} filings, {len(r.errors)} error(s).</p>")
    out.append("</body></html>")
    return "\n".join(out)


def save_brief(db: Session, day: date, out_dir: Path) -> Path:
    """Write data/briefs/<date>.html and .json (called after each pipeline run)."""
    b = build_brief(db, day)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{day}.json").write_text(b.model_dump_json(indent=2), encoding="utf-8")
    path = out_dir / f"{day}.html"
    path.write_text(render_html(b), encoding="utf-8")
    log.info("Morning Brief saved: %s (%d events)", path, b.events_count)
    return path

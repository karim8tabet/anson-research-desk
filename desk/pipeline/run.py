"""Pipeline CLI: python -m desk.pipeline.run --stage all|holdings|filings|ownership|analyze|
sentiment|index|brief|ask   (--date YYYY-MM-DD for the brief; --question "..." [--cik N] for ask)"""

from __future__ import annotations

import argparse
import json
from datetime import date

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from desk.api import queries
from desk.ask import FilingIndex, answer_question, index_filings
from desk.brief import save_brief
from desk.config import get_settings
from desk.db import Company, Event, FieldRow, Filing, Holding, Sentiment, make_engine
from desk.llm import get_llm
from desk.log import setup_logging
from desk.pipeline.analyze import run_analyze
from desk.pipeline.filings import run_filings
from desk.pipeline.full import run_all
from desk.pipeline.holdings import run_holdings
from desk.pipeline.ownership import run_ownership
from desk.pipeline.sentiment import run_sentiment
from desk.sec.client import SecClient


def print_holdings(engine: Engine) -> None:
    with Session(engine) as db:
        rows = db.execute(
            select(Holding, Company).join(Company).order_by(Holding.report_date.desc(),
                                                            Holding.rank)
        ).all()
    print(f"\n{'#':>2}  {'13F issuer':<32} {'value $':>14}  {'CIK':>8}  {'ticker':<6} "
          f"{'score':>5}  SEC title")
    for h, c in rows:
        print(f"{h.rank:>2}  {c.name[:32]:<32} {h.value_usd:>14,}  {c.cik or '-':>8}  "
              f"{c.ticker or '-':<6} {c.match_score or 0:>5.0f}  "
              f"{c.matched_title or 'NEEDS REVIEW'}")


def print_events(engine: Engine) -> None:
    with Session(engine) as db:
        rows = db.execute(select(Filing, Event, Company.ticker)
                          .join(Event, Event.accession == Filing.accession)
                          .join(Company, Company.cik == Filing.cik)
                          .order_by(Filing.filed_at.desc())).all()
        fields = db.scalars(select(FieldRow)).all()
    by_acc: dict[str, list[FieldRow]] = {}
    for fr in fields:
        by_acc.setdefault(fr.accession, []).append(fr)
    for f, e, ticker in rows:
        fs = by_acc.get(f.accession, [])
        ok = sum(x.verified for x in fs)
        print(f"\n{f.filed_at} {ticker:<5} {f.form} [{f.items or '-'}] rule={e.rule_type!r} "
              f"-> {e.event_type} | tone {e.tone_llm} | fields {ok}/{len(fs)} verified")
        print(f"  {e.summary}")
        for x in fs:
            flag = "OK " if x.verified else "!! "
            print(f"  {flag}{x.name} = {x.value}  (quote score {x.quote_score:.0f}"
                  f"{'' if x.numbers_ok else ', number not in quote'})")


def print_sentiment(engine: Engine) -> None:
    with Session(engine) as db:
        rows = db.execute(select(Filing, Event, Sentiment, Company.ticker)
                          .join(Event, Event.accession == Filing.accession)
                          .join(Sentiment, Sentiment.accession == Filing.accession)
                          .join(Company, Company.cik == Filing.cik)
                          .order_by(Filing.filed_at.desc())).all()
    print(f"\n{'filed':<10} {'tick':<5} {'event':<18} {'FinBERT':>8} {'label':<8} "
          f"{'LLM tone':<8} n_sent")
    for f, e, st, ticker in rows:
        flag = "  <- disagree" if st.disagrees else ""
        print(f"{f.filed_at!s:<10} {ticker:<5} {e.event_type[:18]:<18} {st.finbert_score:>+8.2f} "
              f"{st.finbert_label:<8} {e.tone_llm:<8} {st.sentences:>3} {st.source}{flag}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", required=True,
                    choices=["all", "holdings", "filings", "ownership", "analyze", "sentiment",
                             "index", "brief", "ask"])
    ap.add_argument("--date", type=date.fromisoformat, default=None,
                    help="brief only: YYYY-MM-DD (default today)")
    ap.add_argument("--question", help="ask only: the question")
    ap.add_argument("--cik", type=int, default=None, help="ask only: limit to one company")
    args = ap.parse_args()
    setup_logging()
    s = get_settings()
    engine = make_engine(s)
    if args.stage == "all":
        print(json.dumps(run_all(s, engine), indent=2))
        return
    if args.stage == "index":
        ix = index_filings(s, engine, FilingIndex(s.data_dir / "chroma"))
        print(f"indexed {ix.filings} new filing(s), {ix.chunks} chunk(s); "
              f"already indexed: {ix.already_indexed}")
        return
    if args.stage == "ask":
        if not args.question:
            ap.error("--stage ask needs --question")
        out = answer_question(s, get_llm(s), FilingIndex(s.data_dir / "chroma"),
                              args.question, cik=args.cik)
        print(f"Q: {out.question}\nA: {out.answer}")
        for c in out.citations:
            mark = "verified" if c.verified else "UNVERIFIED"
            print(f"  [{mark} {c.score:.0f}] {c.ticker or c.company} {c.accession}: "
                  f"\"{c.quote}\"")
        if out.warning:
            print(f"WARNING: {out.warning}")
        print("sources: " + ", ".join(f"{x.ticker or x.company} {x.accession} ({x.source}, "
                                       f"distance {x.distance})" for x in out.sources))
        print(f"tokens in/out: {out.tokens_in}/{out.tokens_out}")
        return
    if args.stage == "brief":
        with Session(engine) as db:
            path = save_brief(db, args.date or date.today(), s.data_dir / "briefs")
        print(f"Morning Brief written: {path}")
        return
    with SecClient(s) as sec:
        if args.stage == "holdings":
            r = run_holdings(s, sec, engine)
            print(f"13F {r.accession} (period {r.report_date}): {r.rows} rows, "
                  f"top {r.saved} equity saved")
            print_holdings(engine)
            print(f"\nReview list ({len(r.review)}):")
            for rank, issuer, cusip, reason in r.review:
                print(f"  #{rank} {issuer} {cusip}: {reason}")
            if r.amendments:
                print(f"Amendments for this period (not merged): {r.amendments}")
        elif args.stage == "filings":
            f = run_filings(s, sec, engine)
            print(f"\n{f.companies} companies checked, last {s.filing_lookback_days} days")
            for name, n in f.per_company.items():
                print(f"  {name:<8} {n} filing(s)")
            print(f"new: {f.filings_saved} (with press release: {f.with_press_release}), "
                  f"already saved: {f.already_had}")
            print(f"skipped (no confirmed CIK): {f.skipped_unmatched or 'none'}")
            print(f"failures ({len(f.failures)}):")
            for line in f.failures:
                print(f"  {line}")
        elif args.stage == "ownership":
            o = run_ownership(s, sec, engine)
            print(f"saved {o.saved} ({o.xml} XML, {o.text} old text format; stake % found in "
                  f"{o.text_parsed}/{o.text} old ones), already had {o.already_had}")
            with Session(engine) as db:
                latest = queries.ownership(db)
            print(f"\n{len(latest)} companies, latest report each (newest first):")
            for row in latest[:20]:
                pct = f"{row.stake_pct:g}%" if row.stake_pct is not None else "?"
                held = "  [top-15 holding]" if row.in_holdings else ""
                print(f"  {row.filed_at} {row.form:<15} {pct:>6}  {row.status:<16} "
                      f"{(row.issuer_name or '?')[:40]}{held}")
            print(f"failures ({len(o.failures)}):")
            for line in o.failures:
                print(f"  {line}")
        elif args.stage == "analyze":
            a = run_analyze(s, get_llm(s), engine)
            print_events(engine)
            print(f"\nrun {a.run_id}: analyzed {a.processed}, already done {a.already_done}, "
                  f"fields {a.fields_verified}/{a.fields} verified")
            if a.stopped_early:
                print(f"STOPPED EARLY: {a.stopped_early}")
            print(f"errors ({len(a.errors)}):")
            for line in a.errors:
                print(f"  {line}")
        elif args.stage == "sentiment":
            r5 = run_sentiment(s, engine)
            print_sentiment(engine)
            print(f"\nscored {r5.processed}, already done {r5.already_done}, "
                  f"FinBERT vs LLM disagreements {r5.disagreements}, "
                  f"no prose to score: {r5.no_text or 'none'}")


if __name__ == "__main__":
    main()

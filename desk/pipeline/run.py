"""Pipeline CLI: python -m desk.pipeline.run --stage holdings"""

from __future__ import annotations

import argparse

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from desk.config import get_settings
from desk.db import Company, Holding, make_engine
from desk.log import setup_logging
from desk.pipeline.holdings import run_holdings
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


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=["holdings"], required=True)
    args = ap.parse_args()
    setup_logging()
    s = get_settings()
    engine = make_engine(s)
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


if __name__ == "__main__":
    main()

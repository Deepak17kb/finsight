"""Download NSE XBRL results for the universe and load them into financial_facts.

Usage:
  .venv\\Scripts\\python.exe scripts\\fetch_xbrl.py                 # all companies
  .venv\\Scripts\\python.exe scripts\\fetch_xbrl.py --symbols TCS   # subset

Raw XML is cached in data/xbrl/<SYMBOL>/ so re-runs only hit NSE for new filings,
and the SHA-256 check skips filings already loaded.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections import Counter

from finsight.config import load_universe
from finsight.db import get_engine
from finsight.ingest.companies import load_companies
from finsight.ingest.xbrl import _session, fetch_xml, list_filings, load_filing, select_filings
from finsight.migrate import apply_migrations


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", nargs="*")
    ap.add_argument("--reset", action="store_true",
                    help="delete all source='xbrl' facts, xbrl ingest runs and xbrl conflict flags, then reload "
                         "(raw XML stays cached, so this is fast)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")

    universe = load_universe()
    engine = get_engine()
    apply_migrations(engine)
    with engine.begin() as conn:
        load_companies(conn, universe)
        if args.reset:
            from sqlalchemy import text

            syms = sorted({s.upper() for s in args.symbols}) if args.symbols else [c.symbol for c in universe.companies]
            p = {"s": syms}
            n = conn.execute(text("DELETE FROM financial_facts WHERE source = 'xbrl' AND symbol = ANY(:s)"), p).rowcount
            conn.execute(text("DELETE FROM ingest_runs WHERE loader = 'xbrl' AND details->>'symbol' = ANY(:s)"), p)
            conn.execute(text("DELETE FROM data_quality_flags WHERE flag_type = 'conflicting_version' "
                              "AND (source_a = 'xbrl' OR source_b = 'xbrl') AND symbol = ANY(:s)"), p)
            print(f"reset: removed {n} xbrl facts for {len(syms)} companies")

    companies = universe.companies
    if args.symbols:
        wanted = {s.upper() for s in args.symbols}
        companies = [c for c in companies if c.symbol in wanted]

    session = _session()
    failures: list[str] = []
    print(f"{'symbol':<12}{'filings':>8}{'consol':>7}{'stand':>6}  {'inserted':>8}{'restated':>9}{'unchanged':>10}{'conflict':>9}{'skipped':>8}  first..last period")
    for c in companies:
        nse_symbol = c.yf_ticker.removesuffix(".NS")
        try:
            chosen = select_filings(list_filings(nse_symbol, session))
        except Exception as e:
            failures.append(c.symbol)
            print(f"{c.symbol:<12} LISTING FAILED: {e}")
            continue
        total: Counter = Counter()
        for f in chosen:
            f = f.__class__(**{**f.__dict__, "symbol": c.symbol})  # store under our symbol
            try:
                xml = fetch_xml(f, session)
                with engine.begin() as conn:
                    total.update(load_filing(conn, f, xml))
            except Exception as e:
                total["errors"] += 1
                logging.warning("%s %s: %s", c.symbol, f.url, e)
        n_c = sum(f.consolidated for f in chosen)
        span = f"{min(f.period_end for f in chosen)}..{max(f.period_end for f in chosen)}" if chosen else "-"
        print(f"{c.symbol:<12}{len(chosen):>8}{n_c:>7}{len(chosen) - n_c:>6}  {total['inserted']:>8}{total['restated']:>9}"
              f"{total['unchanged']:>10}{total['conflict']:>9}{total['skipped']:>8}  {span}"
              + (f"  errors={total['errors']}" if total["errors"] else "") + (f" invalid={total['invalid']}" if total["invalid"] else ""))
        if not chosen:
            failures.append(c.symbol)
    if failures:
        print(f"\nNo XBRL filings loaded for: {', '.join(failures)}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

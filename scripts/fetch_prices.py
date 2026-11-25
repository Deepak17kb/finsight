"""Fetch daily prices for the universe + NIFTY IT and load them into Postgres.

Usage:
  .venv\\Scripts\\python.exe scripts\\fetch_prices.py               # all, using cache < 20h old
  .venv\\Scripts\\python.exe scripts\\fetch_prices.py --refresh     # ignore cache
  .venv\\Scripts\\python.exe scripts\\fetch_prices.py --symbols TCS INFY

Exit code 1 if any ticker returned no data, so failures are never silent.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date

from finsight.config import load_universe
from finsight.db import get_engine
from finsight.ingest.companies import load_companies
from finsight.ingest.prices import DEFAULT_START, fetch_prices, load_prices
from finsight.migrate import apply_migrations


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", nargs="*", help="subset of symbols (default: all + index)")
    ap.add_argument("--start", type=date.fromisoformat, default=DEFAULT_START)
    ap.add_argument("--refresh", action="store_true", help="ignore the local cache")
    args = ap.parse_args()

    universe = load_universe()
    engine = get_engine()
    apply_migrations(engine)
    with engine.begin() as conn:
        sync = load_companies(conn, universe)
    if sync.kept_stale:
        print(f"WARNING: companies not in YAML but referenced by facts: {', '.join(sync.kept_stale)}")

    targets = [(c.symbol, c.yf_ticker) for c in universe.companies]
    targets.append((universe.market_index.symbol, universe.market_index.yf_ticker))
    if args.symbols:
        wanted = {s.upper() for s in args.symbols}
        targets = [t for t in targets if t[0] in wanted]

    failures: list[str] = []
    print(f"{'symbol':<12}{'ticker':<16}{'rows':>6}  {'first':<11}{'last':<11}{'status':<18}{'written':>8}")
    for symbol, ticker in targets:
        try:
            df = fetch_prices(symbol, ticker, start=args.start, refresh=args.refresh)
            with engine.begin() as conn:
                status, written = load_prices(conn, df, symbol)
            print(
                f"{symbol:<12}{ticker:<16}{len(df):>6}  {str(df['date'].min()):<11}"
                f"{str(df['date'].max()):<11}{status:<18}{written:>8}"
            )
        except Exception as e:
            failures.append(symbol)
            print(f"{symbol:<12}{ticker:<16}{'-':>6}  FAILED: {e}")
    if failures:
        print(f"\nNo data for: {', '.join(failures)} -> check yf_ticker in config/companies.yaml")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

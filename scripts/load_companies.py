"""Apply migrations and load config/companies.yaml into Postgres.

Usage:  .venv\\Scripts\\python.exe scripts\\load_companies.py
"""

from __future__ import annotations

from finsight.config import load_universe
from finsight.db import get_engine
from finsight.ingest.companies import load_companies
from finsight.migrate import apply_migrations


def main() -> None:
    engine = get_engine()
    applied = apply_migrations(engine)
    if applied:
        print("Applied migrations:", ", ".join(applied))
    universe = load_universe()
    with engine.begin() as conn:
        res = load_companies(conn, universe)
    unconfirmed = [c.symbol for c in universe.companies if not c.confirmed]
    print(f"companies: {len(universe.companies)} in YAML, {res.written} rows inserted/updated")
    if res.removed:
        print(f"removed (no longer in YAML): {', '.join(res.removed)}")
    if res.kept_stale:
        print(f"WARNING: not in YAML but facts reference them, kept: {', '.join(res.kept_stale)}")
    if unconfirmed:
        print(f"TODO(Deepak): confirm or replace proposed companies: {', '.join(unconfirmed)}")


if __name__ == "__main__":
    main()

"""Database housekeeping: prune redundant ingest-run log rows, then VACUUM ANALYZE.

Usage:  .venv\\Scripts\\python.exe scripts\\maintain_db.py
"""

from __future__ import annotations

from sqlalchemy import text

from finsight.db import get_engine
from finsight.maintenance import prune_ingest_runs


def main() -> None:
    engine = get_engine()
    with engine.begin() as c:
        before = c.execute(text("SELECT count(*) FROM ingest_runs")).scalar_one()
        deleted = prune_ingest_runs(c)
    print(f"ingest_runs: {before} -> {before - deleted} rows ({deleted} redundant log rows pruned)")
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:   # VACUUM needs autocommit
        c.execute(text("VACUUM (ANALYZE)"))
        rows = c.execute(text(
            "SELECT relname, n_live_tup, n_dead_tup, pg_size_pretty(pg_total_relation_size(relid)) "
            "FROM pg_stat_user_tables ORDER BY pg_total_relation_size(relid) DESC")).all()
    print("VACUUM ANALYZE done:")
    for r in rows:
        print(f"  {r[0]:<20} live={r[1]:>7} dead={r[2]:>5} size={r[3]}")


if __name__ == "__main__":
    main()

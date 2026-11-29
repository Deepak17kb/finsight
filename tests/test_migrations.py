import shutil

import pytest
from sqlalchemy import inspect

from finsight.config import MIGRATIONS_DIR
from finsight.migrate import MigrationError, apply_migrations
from finsight.schema import metadata

pytestmark = pytest.mark.db


def test_rerun_is_noop(engine):
    assert apply_migrations(engine) == []


def test_python_tables_match_database(engine):
    insp = inspect(engine)
    for table in metadata.sorted_tables:
        db_cols = {c["name"] for c in insp.get_columns(table.name)}
        py_cols = {c.name for c in table.columns}
        assert py_cols == db_cols, f"{table.name}: schema.py out of sync with migrations"


def test_edited_migration_is_rejected(engine, tmp_path):
    for f in MIGRATIONS_DIR.glob("*.sql"):
        shutil.copy(f, tmp_path / f.name)
    first = sorted(tmp_path.glob("*.sql"))[0]
    first.write_text(first.read_text(encoding="utf-8") + "\n-- edited\n", encoding="utf-8")
    with pytest.raises(MigrationError, match="changed after it was applied"):
        apply_migrations(engine, tmp_path)


def test_crlf_checkout_is_not_an_edited_migration(engine, tmp_path):
    """git on Windows may check the files out with CRLF; that must not block a re-run."""
    for f in MIGRATIONS_DIR.glob("*.sql"):
        (tmp_path / f.name).write_bytes(f.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert apply_migrations(engine, tmp_path) == []


def test_companies_loaded(conn):
    from sqlalchemy import text

    from finsight.config import load_universe

    assert conn.execute(text("SELECT count(*) FROM companies")).scalar_one() == len(load_universe().companies)


def test_company_sync_removes_dropped_and_keeps_referenced(conn):
    from datetime import date
    from decimal import Decimal

    from sqlalchemy import text

    from finsight.config import load_universe
    from finsight.facts import Fact, upsert_fact
    from finsight.ingest.companies import load_companies

    u = load_universe()
    upsert_fact(conn, Fact(symbol="TCS", metric="revenue", period_type="annual", fiscal_year=2026,
                           value=Decimal(1), known_at=date(2026, 5, 1), source="xbrl"))
    smaller = u.model_copy(update={"companies": [c for c in u.companies if c.symbol not in ("TCS", "INFY")]})
    res = load_companies(conn, smaller)
    assert res.removed == ["INFY"]        # no facts -> deleted
    assert res.kept_stale == ["TCS"]      # facts reference it -> kept, reported
    assert load_companies(conn, u).written == 1   # INFY re-inserted; others unchanged
    assert conn.execute(text("SELECT count(*) FROM companies")).scalar_one() == len(u.companies)

"""The reader rules implemented in SQL (headline_facts), prices_clean, and log pruning.

All values are SYNTHETIC test fixtures.
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text

from finsight.facts import Fact, facts_frame, upsert_fact
from finsight.maintenance import prune_ingest_runs

pytestmark = pytest.mark.db


def put(conn, value, source="xbrl", known=date(2025, 5, 1), **kw):
    base = dict(symbol="WIPRO", metric="revenue", period_type="annual", fiscal_year=2025,
                value=Decimal(str(value)), known_at=known, source=source)
    upsert_fact(conn, Fact(**(base | kw)))


def flag(conn, flag_type, prefer, **kw):
    k = dict(symbol="WIPRO", metric="revenue", period_type="annual", fiscal_year=2025, fiscal_quarter=None) | kw
    conn.execute(text("INSERT INTO data_quality_flags (symbol, metric, period_type, fiscal_year, fiscal_quarter, flag_type,"
                      " details, resolved) VALUES (:symbol, :metric, :period_type, :fiscal_year, :fiscal_quarter, :t,"
                      " CAST(:d AS jsonb), true)"), {**k, "t": flag_type, "d": f'{{"prefer": "{prefer}"}}'})


def sql(conn, d=date(2026, 1, 1), basis="headline", symbols=None, metrics=None):
    return conn.execute(text("SELECT metric, consolidated, value, source FROM headline_facts(:d, :b, CAST(:s AS text[]), CAST(:m AS text[]))"
                             " ORDER BY metric"), {"d": d, "b": basis, "s": symbols, "m": metrics}).all()


def test_source_priority_and_prefer_pdf_in_sql(conn):
    put(conn, 100, "xbrl")
    put(conn, 101, "pdf", known=date(2025, 7, 1))
    assert sql(conn) == [("revenue", True, Decimal(100), "xbrl")]
    flag(conn, "xbrl_pdf_mismatch", "pdf")
    assert sql(conn) == [("revenue", True, Decimal(101), "pdf")]
    assert sql(conn, d=date(2025, 6, 1)) == [("revenue", True, Decimal(100), "xbrl")]   # PDF not public yet


def test_suspect_exclusion_in_sql(conn):
    put(conn, 10, "xbrl")
    flag(conn, "xbrl_suspect", "exclude")
    assert sql(conn) == []


def test_headline_basis_and_metric_filter_semantics(conn):
    put(conn, 100, consolidated=True)                                   # company reports consolidated ...
    put(conn, 7, consolidated=False, metric="net_profit")               # ... so standalone rows are not headline
    assert sql(conn) == [("revenue", True, Decimal(100), "xbrl")]
    assert sql(conn, metrics=["net_profit"]) == []                      # metric filter must not change the basis decision
    assert sql(conn, basis="standalone") == [("net_profit", False, Decimal(7), "xbrl")]
    df = facts_frame(conn, date(2026, 1, 1), symbols=["WIPRO"], metrics=["net_profit"], consolidated=None)
    assert df.empty


def test_prices_clean_excludes_flagged_rows(conn):
    conn.execute(text("INSERT INTO prices (symbol, date, close) VALUES ('WIPRO','2020-01-01',10), ('WIPRO','2020-01-02',5)"))
    conn.execute(text("INSERT INTO data_quality_flags (flag_type, details) VALUES ('price_anomaly',"
                      " '{\"series\": \"WIPRO\", \"date\": \"2020-01-01\", \"exclude\": true}'::jsonb)"))
    dates = conn.execute(text("SELECT date FROM prices_clean WHERE symbol='WIPRO'")).scalars().all()
    assert [str(d) for d in dates] == ["2020-01-02"]


def test_prune_keeps_latest_and_latest_ok(conn):
    for i, status in enumerate(["ok", "skipped_unchanged", "skipped_unchanged", "error", "ok", "skipped_unchanged"]):
        conn.execute(text("INSERT INTO ingest_runs (loader, target, status, content_sha256, started_at)"
                          " VALUES ('t', 'x', :s, :h, now() + make_interval(mins => :i))"), {"s": status, "h": f"h{i}", "i": i})
    assert prune_ingest_runs(conn) == 4
    left = conn.execute(text("SELECT status, content_sha256 FROM ingest_runs WHERE loader='t' ORDER BY started_at")).all()
    assert left == [("ok", "h4"), ("skipped_unchanged", "h5")]

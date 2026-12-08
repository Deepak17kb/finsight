"""Text-to-SQL safety: generated SQL can only read the approved `quant` views (migration 010)."""

from __future__ import annotations

import pytest
from sqlalchemy.exc import DBAPIError

from finsight.quant.sql import SQLResult, UnsafeSQL, check_sql, run_sql, same_result


@pytest.mark.parametrize("sql", [
    "DELETE FROM quant.companies",
    "SELECT 1; DROP TABLE companies",
    "select * from quant.companies -- comment",
    "WITH x AS (DELETE FROM companies RETURNING *) SELECT * FROM x",
    "SELECT pg_sleep(10)",
    "SELECT set_config('role', 'finsight', true)",
    "update quant.companies set name = 'x'",
])
def test_unsafe_sql_is_rejected_before_it_runs(sql):
    with pytest.raises(UnsafeSQL):
        check_sql(sql)


def test_words_inside_string_literals_are_allowed():
    assert check_sql("SELECT * FROM quant.companies WHERE name = 'Delete Set Corp';") == \
        "SELECT * FROM quant.companies WHERE name = 'Delete Set Corp'"


def test_quant_views_are_readable_and_raw_tables_are_not(engine):
    with engine.connect() as c:
        r = run_sql(c, "SELECT count(*) FROM companies")          # search_path = quant
        assert r.rows[0][0] == 26
        assert run_sql(c, "SELECT count(*) FROM quant.financials").columns == ["count"]
        for raw in ("public.financial_facts", "public.companies", "public.data_quality_flags"):
            with pytest.raises(DBAPIError, match="permission denied"):
                run_sql(c, f"SELECT * FROM {raw}")
        # the connection is usable and back to its normal role afterwards
        from sqlalchemy import text
        assert c.execute(text("SELECT current_user <> 'finsight_quant'")).scalar()


def test_read_only_even_if_the_static_check_were_bypassed(engine, monkeypatch):
    import finsight.quant.sql as q
    monkeypatch.setattr(q, "check_sql", lambda s: s)
    with engine.connect() as c, pytest.raises(DBAPIError, match="read-only|permission denied"):
        q.run_sql(c, "CREATE TABLE quant.x (a int)")


def test_execution_match_ignores_order_names_and_rounding():
    a = SQLResult(["symbol", "value"], [("TCS", 12.3456), ("INFY", 7.0)], False)
    b = SQLResult(["s", "v"], [("INFY", 7), ("TCS", 12.35)], False)
    assert same_result(a, b)
    assert not same_result(a, SQLResult(["s", "v"], [("TCS", 12.35)], False))
    assert not same_result(a, SQLResult(["s", "v"], [("INFY", 7), ("TCS", 13.0)], False))

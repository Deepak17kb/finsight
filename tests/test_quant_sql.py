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


@pytest.mark.parametrize("reply, sql", [
    ("```sql\nSELECT a FROM quant.x;\n```", "SELECT a FROM quant.x"),
    ("SELECT a\nFROM quant.x\n\nBut wait: the fiscal year ...", "SELECT a\nFROM quant.x"),
    ("with the highest margin we need...\nSELECT 1", "SELECT 1"),        # prose 'with' is not a CTE
    ("WITH t AS (SELECT 1 AS a) SELECT a FROM t", "WITH t AS (SELECT 1 AS a) SELECT a FROM t"),
])
def test_extract_sql_keeps_only_the_statement(reply, sql):
    from finsight.quant.text2sql import extract_sql
    assert extract_sql(reply) == sql


def test_qwen3_plain_text_calls_use_the_training_format_with_thinking_off():
    from finsight.llm import _raw_nothink, qwen3_nothink_prompt
    p = qwen3_nothink_prompt("SYS", "Q?")
    assert p == ("<|im_start|>system\nSYS<|im_end|>\n<|im_start|>user\nQ?<|im_end|>\n"
                 "<|im_start|>assistant\n<think>\n\n</think>\n\n")
    assert _raw_nothink("ollama", "qwen3:4b", None) and _raw_nothink("ollama", "finsight-sql", None)
    assert not _raw_nothink("ollama", "llama3.2:3b", None) and not _raw_nothink("gemini", "qwen3", None)


def test_lenient_match_ignores_unit_and_allows_extra_columns_but_not_missing_ones():
    from finsight.quant.sql import contains_result
    gold = SQLResult(["value", "unit"], [(1520.1, "INR crore")], False)
    assert contains_result(gold, SQLResult(["value"], [(1520.1,)], False))
    assert contains_result(gold, SQLResult(["symbol", "value"], [("LTM", 1520.1)], False))
    assert not contains_result(gold, SQLResult(["value"], [(1500.0,)], False))
    which = SQLResult(["symbol", "value"], [("TCS", 24.3)], False)
    assert not contains_result(which, SQLResult(["value"], [(24.3,)], False))           # company left out
    assert not contains_result(which, SQLResult(["symbol", "value"], [("TCS", 24.3), ("INFY", 21.0)], False))


def test_answer_columns_allow_context_to_be_left_out_but_not_the_answer():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("run_sql_eval", Path(__file__).parent.parent / "eval" / "run_sql_eval.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    gold = SQLResult(["auditor_firm", "opinion"], [("S. R. Batliboi & Associates LLP", "unmodified")], False)
    assert m.answer_match("auditor", gold, SQLResult(["auditor_firm"], [("S. R. Batliboi & Associates LLP",)], False))
    assert not m.answer_match("auditor", gold, SQLResult(["opinion"], [("unmodified",)], False))
    best = SQLResult(["fiscal_year", "fiscal_quarter", "value"], [(2025, 2, 930.0)], False)
    assert m.answer_match("best_quarter", best, SQLResult(["peak"], [(930.0,)], False))
    assert m.answer_match("best_quarter", best, SQLResult(["fy", "q"], [(2025, 2)], False))
    assert not m.answer_match("best_quarter", best, SQLResult(["fy"], [(2025,)], False))
    pair = SQLResult(["symbol", "value"], [("TCS", 1.0), ("INFY", 2.0)], False)      # unlisted family: all columns
    assert not m.answer_match("compare_two", pair, SQLResult(["value"], [(1.0,), (2.0,)], False))

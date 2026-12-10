"""Verifier v2 claim checks. Every company, figure and sentence here is SYNTHETIC."""

from __future__ import annotations

from finsight.agents.claim_checks import direction_problems, label_and_unit_problems, metric_terms
from finsight.agents.schemas import Evidence


def doc(text: str, i: str = "R1") -> Evidence:
    return Evidence(id=i, agent="research", tool="rag", kind="document", label="page", text=text,
                    citation="data/pdfs/X/FY2026_annual_report.pdf#page=9")


def sql(text: str, query: str, i: str = "Q1") -> Evidence:
    return Evidence(id=i, agent="quant", tool="sql", kind="numbers", label="SQL", text=text, sql=query,
                    citation=f"SQL: {query}")


# ------------------------------------------------------------------------------------------------ direction ---
def test_direction_word_must_match_from_and_to():
    bad = "Acme increased its dividend per share from ₹52.00 in fiscal 2024 to ₹47.00 in fiscal 2025."
    assert "'increased'" in direction_problems(bad, 1, {})[0]
    assert direction_problems(bad.replace("increased", "cut"), 1, {}) == []        # no direction word it knows
    assert direction_problems(bad.replace("increased", "reduced"), 1, {}) == []
    assert direction_problems("Revenue rose 5% to ₹1,62,990 crore from ₹1,53,670 crore.", 1, {}) == []
    assert direction_problems("Revenue fell to ₹1,53,670 crore from ₹1,62,990 crore.", 1, {}) == []
    assert direction_problems("Revenue rose to ₹1,53,670 crore from ₹1,62,990 crore.", 1, {})


def test_direction_reads_only_its_own_clause():
    s = "Revenue fell 2.1%, while net profit went from ₹410.5 crore to ₹455.2 crore."
    assert direction_problems(s, 1, {}) == []
    assert direction_problems("Margins did not decline from 21.3% to 22.0%.", 1, {}) == []        # negated


def test_direction_skips_losses_and_mixed_units():
    assert direction_problems("The loss narrowed from (310.4) to (120.2) crore.", 1, {}) == []
    assert direction_problems("It grew from 12.5% to ₹4,300 crore.", 1, {}) == []


def test_direction_of_a_computed_change():
    assert direction_problems("Net profit rose by {c1} [Q1].", 1, {"c1": "-6.52%"})
    assert direction_problems("Net profit declined by {c1} [Q1].", 1, {"c1": "4.10%"})
    assert direction_problems("Net profit declined by {c1} [Q1].", 1, {"c1": "-4.10%"}) == []
    assert direction_problems("Net profit rose by about {c1}.", 1, {"c1": "3.2%"}) == []
    assert direction_problems("Net profit growth was {c1}.", 1, {"c1": "-3.2%"}) == []           # noun: not judged


# ---------------------------------------------------------------------------------------------------- labels ---
PNL = ("Revenue from operations 1,62,990 1,53,670\nEmployee benefit expenses 85,950 82,620\n"
       "Profit for the year 26,750 24,108")


def test_label_conflict_is_caught():
    p = label_and_unit_problems("Acme's revenue was ₹85,950 crore in FY2026.", 1, [doc(PNL)], "Acme revenue FY2026?")
    assert len(p) == 1 and "employee_cost" in p[0] and "revenue" in p[0]


def test_matching_and_synonym_labels_pass():
    q = "How did Acme do in FY2026?"
    for s in ["Acme's revenue was ₹1,62,990 crore.", "Acme's net profit was ₹26,750 crore.",
              "Employee costs were ₹85,950 crore.", "Revenue was ₹1,62,990 crore and PAT ₹26,750 crore."]:
        assert label_and_unit_problems(s, 1, [doc(PNL)], q) == [], s


def test_unknown_evidence_label_never_contradicts():
    seg = "Banking, Financial Services and Insurance 48,210 45,900\nManufacturing 16,340"
    assert label_and_unit_problems("BFSI revenue was ₹48,210 crore.", 1, [doc(seg)], "q") == []
    # one place has the right label, another a different one: not a contradiction
    two = PNL + "\nRevenue (segment total) 85,950"
    assert label_and_unit_problems("Revenue was ₹85,950 crore.", 1, [doc(two)], "q") == []


def test_sentence_without_a_metric_name_is_not_judged():
    assert label_and_unit_problems("It reported ₹85,950 crore.", 1, [doc(PNL)], "q") == []


def test_figure_in_the_question_is_not_judged():
    assert label_and_unit_problems("Revenue was ₹85,950 crore.", 1, [doc(PNL)], "Was revenue 85,950?") == []


def test_sql_evidence_labels_come_from_the_query():
    e = sql("NOTE\nvalue | unit\n26750 | crore", "SELECT value, unit FROM quant.financials WHERE metric = 'net_profit'")
    assert label_and_unit_problems("Net profit was ₹26,750 crore [Q1].", 1, [e], "q") == []
    assert label_and_unit_problems("Revenue was ₹26,750 crore [Q1].", 1, [e], "q")


def test_a_table_column_header_names_the_figure_under_it():
    q = "SELECT MAX(CASE WHEN metric = 'revenue' THEN value END) AS revenue, " \
        "MAX(CASE WHEN metric = 'net_profit' THEN value END) AS net_profit FROM quant.financials"
    e = sql("NOTE\nRows (1):\nrevenue | net_profit\n267021 | 49454", q)
    ok = "Revenue was 267021 INR crore and net profit 49454 INR crore [Q1]."
    assert label_and_unit_problems(ok, 1, [e], "q") == []
    swapped = "Revenue was 49454 INR crore and net profit 267021 INR crore [Q1]."
    assert len(label_and_unit_problems(swapped, 1, [e], "q")) == 2
    # a header covers only the rows right under it: after a plain line the column names no longer apply
    stale = doc("revenue | net_profit\nnote\n49454 | 7")
    assert label_and_unit_problems("Net profit was 49454 [R1].", 1, [stale], "q") == []
    fresh = doc("revenue | net_profit\n49454 | 7")
    assert label_and_unit_problems("Net profit was 49454 [R1].", 1, [fresh], "q")


def test_header_units_apply_to_their_column():
    e = doc("symbol | revenue (INR crore) | revenue_yoy\nACME | 812.40 | 9.6")
    assert "percentage" in label_and_unit_problems("Revenue was 812.40% [R1].", 1, [e], "q")[0]
    assert label_and_unit_problems("Revenue was ₹812.40 crore [R1].", 1, [e], "q") == []


# ------------------------------------------------------------------------------------------------------ units ---
def test_percentage_against_amount():
    e = doc("Revenue from North America ₹48.6 crore\nShare of revenue 51.2%")
    assert "percentage" in label_and_unit_problems("North America was 48.6% of revenue.", 1, [e], "q")[0]
    assert label_and_unit_problems("The share was 51.2% of revenue.", 1, [e], "q") == []
    bare = doc("North America 48.6")
    assert label_and_unit_problems("North America was 48.6% of revenue.", 1, [bare], "q") == []   # unit unknown


def test_metric_terms_prefers_specific_names():
    names = [t[2] for t in metric_terms("Profit before exceptional items and tax; total income; other income; sales")]
    assert names == ["pbt", "total_income", "other_income", "revenue"]
    assert [t[2] for t in metric_terms("cost of sales")] == []
    assert [t[2] for t in metric_terms("employees")] == ["headcount"]
    assert [t[2] for t in metric_terms("employee benefit expenses")] == ["employee_cost"]

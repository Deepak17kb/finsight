"""PDF extraction, XBRL-vs-PDF cross-check and reader rules.

PDFs here are generated on the fly with SYNTHETIC numbers (not real company data).
"""

from datetime import date
from decimal import Decimal

import pymupdf
import pytest
from sqlalchemy import text

from finsight.crosscheck import power_of_ten_ratio, run_crosscheck, tolerance
from finsight.facts import Fact, facts_frame, upsert_fact
from finsight.ingest.pdf_financials import (
    Corrupt, LABELS, find_consolidated_pl, merge_fragments, page_rows, parse_number, results_columns,
)


# ---------------------------------------------------------------- parsing --

@pytest.mark.parametrize("tok, want", [
    ("1,23,456", Decimal(123456)), ("123,456", Decimal(123456)), ("(10.35)", Decimal("-10.35")),
    ("-", Decimal(0)), ("13ϰ.19", Decimal("134.19")), ("2,55,32ϰ", Decimal(255324)),
])
def test_parse_number(tok, want):
    assert parse_number(tok) == want


@pytest.mark.parametrize("tok", ["2,1,423", "48,97", "1,2345"])
def test_malformed_grouping_is_corrupt_not_guessed(tok):
    assert isinstance(parse_number(tok), Corrupt)


def test_merge_fragments_joins_pieces_not_columns():
    toks = [(448.1, 451.1, "2,"), (452.7, 458.8, "59,"), (460.3, 469.4, "286"), (527.4, 530.5, "2,"), (532.0, 538.1, "45,"), (539.7, 548.8, "315")]
    assert [t for _, t in merge_fragments(toks)] == ["2,59,286", "2,45,315"]


def _metric_for(label: str):
    compact = label.lower().replace(" ", "")
    return next((m for m, p in LABELS if p.search(compact)), None)


@pytest.mark.parametrize("label, metric", [
    ("TOTAL IN COME", "total_income"), ("PROFIT FOR TH E EAR", "net_profit"), ("Revenue from operations", "revenue"),
    ("Loss before tax", "profit_before_tax"), ("Profit / (loss) for the year", "net_profit"),
    ("Profit before exceptional items and tax", None), ("Profit for the year attributable to", None),
])
def test_label_matching_survives_split_words(label, metric):
    assert _metric_for(label) == metric


def test_power_of_ten_and_tolerance():
    assert power_of_ten_ratio(251.86e7, 2518.6e7) == -1
    assert power_of_ten_ratio(100.0, 101.0) is None
    assert power_of_ten_ratio(-5.0, 50.0) is None
    assert tolerance("eps_basic", 10.0) == pytest.approx(0.011)
    assert tolerance("revenue", 1e12) == pytest.approx(5e8)


def test_results_columns_layout():
    assert results_columns(2025, 2) == [("quarter", 2025, 2), ("quarter", 2025, 1), ("quarter", 2024, 2), None, None, ("annual", 2024, None)]
    assert results_columns(2025, 1)[1] == ("quarter", 2024, 4)
    assert results_columns(2025, 4)[3:] == [("annual", 2025, None), ("annual", 2024, None)]


# ------------------------------------------------- synthetic statement PDF --

def _statement_page(doc, title, rows):
    page = doc.new_page(width=595, height=842)
    page.insert_text((60, 60), title, fontsize=11)
    page.insert_text((60, 78), "(Rs crore)", fontsize=9)
    page.insert_text((440, 100), "Year ended   Year ended", fontsize=8)
    y = 130
    for label, note, cur, prev in rows:
        page.insert_text((60, y), label, fontsize=9)
        if note:
            page.insert_text((370, y), note, fontsize=9)
        page.insert_text((448, y), cur, fontsize=9)
        page.insert_text((527, y), prev, fontsize=9)
        y += 16


ROWS = [("Revenue from operations", "12", "1,000", "900"), ("Other income", "13", "50", "40"),
        ("Total income", "", "1,050", "940"), ("Employee benefit expenses", "14", "600", "540"),
        ("Total expenses", "", "800", "720"), ("Profit before tax", "", "250", "220"),
        ("Total tax expense", "", "60", "50"), ("Profit for the year", "", "190", "170"),
        ("Earnings per equity share - Basic and diluted", "18", "12.50", "11.20")]


def test_find_consolidated_page_rejects_standalone_and_validates():
    doc = pymupdf.open()
    _statement_page(doc, "Standalone Statement of Profit and Loss",
                    [("Revenue from operations", "12", "400", "380"), ("Other income", "13", "20", "10"),
                     ("Total income", "", "420", "390"), ("Profit before tax", "", "100", "90")])
    _statement_page(doc, "Consolidated Statement of Profit and Loss", ROWS)
    ex = find_consolidated_pl(doc)
    assert ex is not None and ex.page == 2 and ex.unit == "crore"
    assert ex.current["revenue"] == 1000 and ex.previous["revenue"] == 900
    assert ex.current["net_profit"] == 190 and ex.current["eps_basic"] == Decimal("12.50") == ex.current["eps_diluted"]


def test_page_failing_income_identity_is_rejected():
    doc = pymupdf.open()
    bad = [r if r[0] != "Total income" else ("Total income", "", "9,999", "940") for r in ROWS]
    _statement_page(doc, "Consolidated Statement of Profit and Loss", bad)
    assert find_consolidated_pl(doc) is None


def _results_page(doc, rows, double_draw=False, unit_line="(Rs in lakh)"):
    page = doc.new_page(width=842, height=595)
    page.insert_text((60, 40), "Statement of Consolidated Financial Results", fontsize=10)
    if unit_line:
        page.insert_text((60, 55), unit_line, fontsize=8)
    y = 90
    for label, nums in rows:
        for dx in ((0.0, 0.6) if double_draw else (0.0,)):     # fake bold: same text drawn twice
            page.insert_text((60 + dx, y), label, fontsize=8)
            for k, n in enumerate(nums):
                page.insert_text((300 + 90 * k + dx, y), n, fontsize=8)
        y += 14
    return page


def test_results_parser_dedupes_bold_rows_and_strips_row_numbers():
    from finsight.ingest.pdf_financials import extract_results
    doc = pymupdf.open()
    pg = _results_page(doc, [("1 Revenue from operations", ["846", "768", "484", "2,957", "1,371"]),
                             ("3 Other income", ["9", "4", "4", "24", "28"])], double_draw=True)
    unit, inferred, out = extract_results(pg, 2025, 4)
    assert unit == "lakh" and not inferred
    assert out[("quarter", 2025, 4)]["revenue"] == 846 and out[("quarter", 2025, 3)]["revenue"] == 768
    assert out[("annual", 2025, None)]["revenue"] == 2957 and out[("annual", 2024, None)]["revenue"] == 1371


def test_results_parser_skips_note_refs_and_rejects_ocr_spread():
    from finsight.ingest.pdf_financials import extract_results
    doc = pymupdf.open()
    pg = _results_page(doc, [("Revenue from operations (refer note 9)", ["9", "44,504", "42,315", "34,222", "1,64,027", "1,20,733"]),
                             ("Other income", ["221", "207", "315", "732", "1.647"])],   # OCR '1,647' -> '1.647'
                       unit_line=None)
    unit, inferred, out = extract_results(pg, 2026, 4, fallback_unit="million")
    assert unit == "million" and inferred
    assert out[("quarter", 2026, 4)]["revenue"] == 44504            # note ref '9' skipped
    assert "other_income" not in out[("quarter", 2026, 4)]           # row with a 100x spread rejected


# -------------------------------------------------------- cross-check (DB) --

def _f(value, source, known, **kw):
    # INFY: a key with no entry in config/known_data_issues.yaml (those apply in tests too)
    base = dict(symbol="INFY", metric="revenue", period_type="quarter", fiscal_year=2024, fiscal_quarter=2,
                value=Decimal(str(value)), known_at=known, source=source, source_ref=f"{source}-test")
    return Fact(**(base | kw))


@pytest.mark.db
def test_units_slip_is_flagged_and_reader_prefers_pdf(conn):
    upsert_fact(conn, _f(2_518_600_000, "xbrl", date(2023, 10, 20)))        # 10x too small (synthetic)
    upsert_fact(conn, _f(25_186_000_000, "pdf", date(2024, 10, 22)))
    upsert_fact(conn, _f(1_000_000_000, "xbrl", date(2023, 10, 20), metric="other_income"))
    upsert_fact(conn, _f(1_000_000_000, "pdf", date(2024, 10, 22), metric="other_income"))  # matches
    res = run_crosscheck(conn)
    assert res.compared == 2 and res.matched == 1
    flag = conn.execute(text("SELECT details->>'prefer', details->>'scale_error_power_of_ten', resolved FROM data_quality_flags"
                             " WHERE flag_type='xbrl_pdf_mismatch'")).one()
    assert flag == ("pdf", "-1", True)
    df = facts_frame(conn, date(2026, 1, 1), symbols=["INFY"])
    rev = df[df.metric == "revenue"].iloc[0]
    assert rev.source == "pdf" and rev.value == 25_186_000_000
    assert df[df.metric == "other_income"].iloc[0].source == "xbrl"   # agreeing values: XBRL stays preferred


@pytest.mark.db
def test_inferred_unit_never_auto_preferred(conn):
    upsert_fact(conn, _f(2_518_600_000, "xbrl", date(2023, 10, 20), metric="employee_cost"))
    upsert_fact(conn, _f(25_186_000_000, "pdf", date(2024, 10, 22), metric="employee_cost",
                         source_ref="x.pdf#page=7&unit=inferred"))
    m = run_crosscheck(conn).mismatches
    assert len(m) == 1 and m[0]["details"]["prefer"] is None   # stays open for review


@pytest.mark.db
def test_crosscheck_compares_against_xbrl_known_at_pdf_date(conn):
    upsert_fact(conn, _f(100, "xbrl", date(2023, 10, 20), metric="employee_cost"))
    upsert_fact(conn, _f(100, "pdf", date(2024, 1, 5), metric="employee_cost"))
    upsert_fact(conn, _f(130, "xbrl", date(2025, 1, 1), metric="employee_cost"))   # later XBRL restatement
    assert run_crosscheck(conn).mismatches == []   # PDF matched what XBRL said at the time


@pytest.mark.db
def test_suspect_xbrl_is_dropped_missing_not_wrong(conn):
    upsert_fact(conn, _f(-29, "xbrl", date(2023, 10, 20), metric="net_profit"))
    conn.execute(text("INSERT INTO data_quality_flags (symbol, metric, period_type, fiscal_year, fiscal_quarter, flag_type,"
                      " details, resolved) VALUES ('INFY','net_profit','quarter',2024,2,'xbrl_suspect',"
                      " '{\"prefer\": \"exclude\"}'::jsonb, true)"))
    df = facts_frame(conn, date(2026, 1, 1), symbols=["INFY"], metrics=["net_profit"])
    assert df.empty


@pytest.mark.db
def test_rounding_between_units_is_not_a_restatement(conn):
    upsert_fact(conn, _f(69_004_000_000, "pdf", date(2025, 8, 5), period_type="annual", fiscal_quarter=None, fiscal_year=2025))
    res = upsert_fact(conn, _f(69_000_000_000, "pdf", date(2026, 8, 21), period_type="annual", fiscal_quarter=None,
                               fiscal_year=2025), tolerance=Decimal(5_000_000))
    assert res.value == "unchanged"


def test_own_space_reader_matches_gap_reader_on_a_clean_page():
    doc = pymupdf.open()
    _statement_page(doc, "Consolidated Statement of Profit and Loss", ROWS)
    gap = [(r.label, r.numbers) for r in page_rows(doc[0]) if r.numbers]
    own = [(r.label, r.numbers) for r in page_rows(doc[0], own_spaces=True) if r.numbers]
    assert own == gap and len(own) == len(ROWS)


def test_damaged_figure_is_reread_from_own_spaces_and_never_guessed(monkeypatch):
    """TCS FY2026: the gap reader lost a digit of total income ('2,1,423'); the PDF's own text has 2,71,423."""
    import finsight.ingest.pdf_financials as pf

    doc = pymupdf.open()
    _statement_page(doc, "Consolidated Statement of Profit and Loss", ROWS)
    real = pf.page_rows

    def fake(page, *a, own_spaces=False, **kw):
        rows = real(page, *a, own_spaces=own_spaces, **kw)
        if own_spaces:
            return rows
        return [pf.Row(r.label, [pf.Corrupt("NaN"), r.numbers[-1]]) if r.label == "total income" else r for r in rows]

    monkeypatch.setattr(pf, "page_rows", fake)
    ex = pf.extract_from_page(doc[0])
    assert ex.current["total_income"] == 1050 and ex.previous["total_income"] == 940 and not ex.corrupt

    def broken_everywhere(page, *a, own_spaces=False, **kw):
        rows = real(page, *a, own_spaces=own_spaces, **kw)
        return [pf.Row(r.label, [pf.Corrupt("NaN"), r.numbers[-1]]) if r.label == "total income" else r for r in rows]

    monkeypatch.setattr(pf, "page_rows", broken_everywhere)
    ex = pf.extract_from_page(doc[0])
    assert "total_income" not in ex.current and ex.corrupt == {"total_income"}

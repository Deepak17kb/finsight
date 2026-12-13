"""Promoter-group related-party transactions (finsight/analysis/promoter_rpt.py): row parsing, table ends, the
columns-add-up-to-Total check, and both layouts on synthetic PDFs (no real documents needed)."""
from __future__ import annotations

from decimal import Decimal

import pymupdf
import pytest

from finsight.analysis import promoter_rpt as pr


def test_parse_rows_continuations_dashes_and_negatives():
    lines = ["Revenue from operations 78 1,370 5,623 - 7,071",
             "Purchases of goods and services 2 1,002 240 - 1,244",
             "(including reimbursements)",
             "Bad debts and advances written off, - - 2 - 2",
             "allowance for doubtful receivables (net)",
             "Fair value loss (12) - - - (12)"]
    rows = pr.parse_rows(lines, 5)
    assert [r.label for r in rows] == ["Revenue from operations",
                                       "Purchases of goods and services (including reimbursements)",
                                       "Bad debts and advances written off, allowance for doubtful receivables (net)",
                                       "Fair value loss"]
    assert rows[0].values == [Decimal(78), Decimal(1370), Decimal(5623), Decimal(0), Decimal(7071)]
    assert rows[3].values[0] == Decimal(-12)


def test_table_ends_at_the_next_heading():
    lines = ["Year ended", "31 March 2026 31 March 2025",
             "Revenue from operations 23 34", "Interim dividend 8,919 9,906",
             "Transactions with Key Managerial personnel during the year",
             "Interim dividend 7 5"]
    rows = pr.parse_rows(lines, 2)
    assert [(r.label, r.values[0]) for r in rows] == [("Revenue from operations", 23), ("Interim dividend", 8919)]


def test_page_footer_starting_with_a_number_is_not_a_row():
    assert pr.parse_rows(["437 HCLTech Integrated Annual Report 2025 26"], 2) == []


def test_section_after_tolerates_split_words():
    lines = ["Transactions with related parties are as follows:", "(₹ crore)", "ear en ed Marc h 31, 2025", "x 1"]
    body = pr.section_after(lines, "Transactions with related parties are as follows")
    assert pr.section_after(body, "March31,2025", squash=True) == ["x 1"]


def test_fmt_crore_indian_grouping():
    assert pr.fmt_crore(Decimal(28305) * pr.CRORE) == "28,305"
    assert pr.fmt_crore(Decimal(123456) * pr.CRORE) == "1,23,456"
    assert pr.fmt_crore(Decimal(23) * pr.CRORE) == "23"


def _pdf(path, rows: list[list[str]]):
    """One page; each row's cells drawn at fixed x positions on one baseline."""
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=800)
    for i, cells in enumerate(rows):
        y = 60 + 16 * i
        page.insert_text((40, y), cells[0], fontsize=8)
        for j, c in enumerate(cells[1:]):
            page.insert_text((330 + 55 * j, y), c, fontsize=8)
    doc.save(path)


ENTITY_CFG = {"layout": "entity_columns", "anchor": "Transactions with related parties are as follows",
              "period": "March 31, {fy}", "columns": ["a", "b", "c", "other", "total"],
              "promoter_columns": [0, 1, 2], "total_column": 4}


def test_entity_columns_sums_promoter_columns_and_checks_totals(tmp_path):
    f = tmp_path / "ar.pdf"
    _pdf(f, [["Transactions with related parties are as follows:"],
             ["Year ended March 31, 2026"],
             ["Revenue from operations", "78", "1,370", "5,623", "-", "7,071"],
             ["Dividend paid", "28,291", "11", "3", "-", "28,305"],
             ["Contribution to post employment benefit plans", "-", "-", "-", "2,954", "2,954"],
             ["Lease rental", "-", "52", "61", "-", "999"]])           # does not add up: must be reported
    page, rows, failed = pr.read_note(str(f), ENTITY_CFG, 2026)
    assert page == 1
    got = {r.label: r.values[0] for r in rows}
    assert got["Revenue from operations"] == 7071
    assert got["Dividend paid"] == 28305
    assert got["Contribution to post employment benefit plans"] == 0      # "other related parties" is not promoter
    assert failed == ["Lease rental"]


def test_entity_columns_skips_the_prior_year_table(tmp_path):
    f = tmp_path / "ar.pdf"
    _pdf(f, [["Transactions with related parties are as follows:"],
             ["Year ended March 31, 2025"],
             ["Revenue from operations", "1", "1", "1", "-", "3"],
             ["Year ended March 31, 2026"],
             ["Revenue from operations", "2", "2", "2", "-", "6"]])
    _, rows, _ = pr.read_note(str(f), ENTITY_CFG, 2026)
    assert rows[0].values[0] == 6


def test_year_columns_reads_current_year_only(tmp_path):
    f = tmp_path / "ar.pdf"
    _pdf(f, [["Transactions with related paries during the normal course of business"],
             ["Revenue from operations", "34", "23"],
             ["Interim dividend", "9,906", "8,582"],
             ["Transactions with Key Managerial personnel during the year"],
             ["Interim dividend", "5", "3"]])
    cfg = {"layout": "year_columns", "anchor": r"Transactions with related par\w* during the normal course of business",
           "columns": ["current", "prior"]}
    _, rows, failed = pr.read_note(str(f), cfg, 2025)
    assert {r.label: r.values[0] for r in rows} == {"Revenue from operations": 34, "Interim dividend": 9906}
    assert failed == []


def test_describe_and_citation():
    r = pr.PromoterRPT("TCS", 2026, "sized", "Tata Sons group", "data/pdfs/TCS/FY2026_annual_report.pdf", 233,
                       summary={"revenue": Decimal(7071) * pr.CRORE}, revenue_share=Decimal("0.0265"))
    assert pr.citation(r) == "data/pdfs/TCS/FY2026_annual_report.pdf#page=233"
    text = pr.describe(r)
    assert "₹7,071 crore" in text and "2.65%" in text and "page 233" in text
    none = pr.PromoterRPT("PAYTM", 2026, "no_promoter", "none", note="no promoter group.")
    assert "no promoter group" in pr.describe(none)


@pytest.mark.parametrize("sym", ["TCS", "HCLTECH", "INFY", "PERSISTENT", "PAYTM"])
def test_config_covers_every_company_with_documents(sym):
    cfg = pr.load_config()[sym]
    assert cfg["layout"] in ("entity_columns", "year_columns", "individuals")
    if cfg["layout"] == "entity_columns":
        assert cfg["total_column"] not in cfg["promoter_columns"]

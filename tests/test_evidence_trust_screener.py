"""Evidence viewer, data-trust report and peer screener. Every figure here is SYNTHETIC."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pandas as pd
import pytest
from sqlalchemy import text

from finsight.analysis import screener as sc
from finsight.analysis import trust as tr
from finsight.api.evidence import cited_figures, page_png, parse_values


# ------------------------------------------------------------------------------------------------ evidence --
def test_cited_figures_maps_each_source_to_the_figures_in_its_sentences():
    t = ("Revenue rose to ₹1,78,650 crore from ₹1,62,990 crore [R2]. Growth was 9.61% [Q1, R2]. "
         "Management called demand cautious [R3].\nIn FY2026 the margin was 21.0% [M1]")
    got = cited_figures(t)
    assert got["R2"] == ["178650", "162990", "9.61"]          # the [R2] and [Q1, R2] sentences; no repeats
    assert got["Q1"] == ["9.61"]
    assert got["R3"] == []                                     # cited for words, not a figure
    assert got["M1"] == ["21"]                                 # "FY2026" is a period label, not a figure
    assert "2" not in got["R2"]                                # the digit inside "[R2]" is not a figure


def test_parse_values_ignores_junk_and_caps_the_list():
    assert parse_values("178650, 9.61,abc,,1e400x, 21.0") == {Decimal("178650"), Decimal("9.61"), Decimal("21")}
    assert len(parse_values(",".join(str(i) for i in range(100, 200)))) == 12
    assert parse_values(None) == set()


def _pdf(path):
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Revenue from operations 1,78,650 1,62,990", fontsize=11)
    page.insert_text((72, 100), "Note 5 (445) and 2026", fontsize=11)
    doc.save(path)
    doc.close()
    return path


def test_page_png_highlights_matching_words_by_value(tmp_path):
    pdf = _pdf(tmp_path / "r.pdf")
    png, hits = page_png(pdf, 1, parse_values("178650,445"))
    assert png.startswith(b"\x89PNG") and hits == 2           # "1,78,650" and "(445)" match by value
    assert page_png(pdf, 1, set())[1] == 0
    assert page_png(pdf, 1, parse_values("999"))[1] == 0
    with pytest.raises(IndexError):
        page_png(pdf, 2, set())
    import pymupdf
    with pymupdf.open(pdf) as d:
        assert not list(d[0].annots())                         # the highlights were drawn on a copy in memory


# ------------------------------------------------------------------------------------------------ trust ----
def test_issue_kinds_and_where_they_were_found():
    assert tr.issue_kind({"prefer": "pdf", "note": "x"}) == "filing_error"
    assert tr.issue_kind({"prefer": "exclude", "scope": "xbrl_suspect", "note": "x"}) == "filing_error"
    assert tr.issue_kind({"scope": "audit_opinion", "note": "x"}) == "filing_error"
    assert tr.issue_kind({"note": "XBRL filing error. Filed as 0."}) == "filing_error"
    assert tr.issue_kind({"prefer": "xbrl", "note": "OCR misread"}) == "our_extraction"
    assert tr.issue_kind({"note": "Classification. Tagged differently."}) == "classification"
    assert tr.issue_kind({"note": "Regrouping. Prior periods."}) == "regrouping"
    assert tr.issue_kind({"note": "Something else"}) == "explained"
    assert tr.found_by({"note": "Found by the Phase 3 anomaly detector"}).startswith("anomaly detector")
    assert tr.found_by({"scope": "xbrl_suspect", "note": ""}).startswith("quarters")
    assert tr.found_by({"note": ""}).startswith("XBRL vs")


def test_period_and_citation_helpers():
    assert tr._period({"fiscal_years": [2024], "fiscal_quarters": [2]}) == "Q2 FY2024"
    assert tr._period({"fiscal_years": [2024, 2025]}) == "FY2024, FY2025"
    assert tr._period({}) == "all years"
    assert tr.citation_from_ref("data/pdfs/X/a.pdf#page=8&sha256=ab") == "data/pdfs/X/a.pdf#page=8"
    assert tr.citation_from_ref("the filing (data/pdfs/X/r.pdf, p.1) says") == "data/pdfs/X/r.pdf#page=1"
    assert tr.citation_from_ref("https://nse/x.xml") is None


def _fact(conn, source, value, known, superseded=None, metric="revenue"):
    conn.execute(text(
        "INSERT INTO financial_facts (symbol, metric, period_type, fiscal_year, fiscal_quarter, consolidated, value,"
        " valid_from, valid_to, known_at, superseded_at, source, source_ref)"
        " VALUES ('TCS', :m, 'annual', 2099, NULL, TRUE, :v, '2098-04-01', '2099-03-31', :k, :s, :src, :ref)"),
        {"m": metric, "v": value, "k": known, "s": superseded, "src": source,
         "ref": "data/pdfs/TCS/FY2099_annual_report.pdf#page=7&sha256=ab" if source == "pdf" else "x.xml"})


def test_trust_report_counts_pairs_and_shows_restatements(conn):
    before = tr.trust_report(conn)
    _fact(conn, "xbrl", 1000, "2099-05-01")
    _fact(conn, "pdf", 1000, "2099-06-01")                     # matches the XBRL figure
    _fact(conn, "pdf", 50, "2099-06-01", metric="net_profit")  # no XBRL partner: not a pair
    _fact(conn, "pdf", 900, "2099-06-01", superseded="2099-09-01", metric="other_income")
    _fact(conn, "pdf", 945, "2099-09-01", metric="other_income")
    r = tr.trust_report(conn)
    assert r["crosscheck"]["compared"] == before["crosscheck"]["compared"] + 1
    assert r["crosscheck"]["matched"] == before["crosscheck"]["matched"] + 1
    assert r["facts"]["total"] == before["facts"]["total"] + 5
    new = [x for x in r["restatements"] if x["period"] == "FY2099"]
    assert new == [{"symbol": "TCS", "metric": "other_income", "source": "pdf", "period": "FY2099",
                    "first_value": 900.0, "first_known": "2099-06-01", "new_value": 945.0,
                    "new_known": "2099-09-01", "change_pct": 5.0,
                    "citation": "data/pdfs/TCS/FY2099_annual_report.pdf#page=7"}]
    kinds = {i["kind"] for i in r["issues"]}
    assert "filing_error" in kinds and set(r["issue_counts"]) <= set(tr.KINDS)


# ------------------------------------------------------------------------------------------------ screener --
def _ratios() -> tuple[pd.DataFrame, pd.DataFrame]:
    rows = []
    for k, (sym, seg) in enumerate([("AAA", "IT Services"), ("BBB", "IT Services"), ("CCC", "Fintech")]):
        for fy in (2025, 2026):
            rows.append({"symbol": sym, "period_type": "annual", "fiscal_year": fy, "fiscal_quarter": None,
                         "revenue": 1e9 * (k + 1), "revenue_yoy": 0.1 * (k + 1), "operating_margin": 0.2 - 0.05 * k,
                         "roe": 0.15, "debt_to_equity": 0.1 * k, "net_margin": 0.1, "net_profit_yoy": 0.05})
        rows.append({"symbol": sym, "period_type": "quarter", "fiscal_year": 2027, "fiscal_quarter": 1,
                     "revenue": 2e8, "revenue_yoy": 0.02, "operating_margin": 0.1 + 0.01 * k, "roe": None,
                     "debt_to_equity": 0.1, "net_margin": 0.1, "net_profit_yoy": 0.0})
    cos = pd.DataFrame({"symbol": ["AAA", "BBB", "CCC", "DDD"], "name": ["Aaa", "Bbb", "Ccc", "Ddd"],
                        "segment": ["IT Services", "IT Services", "Fintech", "Fintech"]})
    return pd.DataFrame(rows), cos


def test_screener_ranks_scales_and_lists_the_missing(monkeypatch):
    monkeypatch.setattr(sc, "MIN_COMPANIES", 3)
    ratios, cos = _ratios()
    assert [p["key"] for p in sc.periods(ratios)] == ["annual:2026", "annual:2025", "quarter:2027:1"]
    out = sc.screen(ratios, cos, "operating_margin")
    assert out["period"] == "annual:2026" and out["missing"] == ["DDD"]
    assert [(r["symbol"], r["value"], r["rank"]) for r in out["rows"]] == [("AAA", 20.0, 1), ("BBB", 15.0, 2),
                                                                            ("CCC", 10.0, 3)]
    assert out["rows"][2]["rank_in_segment"] == 1
    assert len(out["scatter"]) == 3 and out["scatter"][0]["revenue_cr"] == 100.0
    de = sc.screen(ratios, cos, "debt_to_equity")              # lower is better
    assert [r["symbol"] for r in de["rows"]] == ["AAA", "BBB", "CCC"] and de["higher_is_better"] is False
    q = sc.screen(ratios, cos, "operating_margin", "quarter:2027:1")
    assert q["period_label"] == "Q1 FY2027" and q["rows"][0]["symbol"] == "CCC"
    with pytest.raises(ValueError):
        sc.screen(ratios, cos, "roe", "quarter:2027:1")       # ROE is computed for full years only
    with pytest.raises(ValueError):
        sc.screen(ratios, cos, "price_to_book")
    with pytest.raises(ValueError):
        sc.screen(ratios, cos, "revenue", "annual")


def test_screener_offers_only_well_reported_periods():
    ratios, cos = _ratios()                                    # 3 companies < MIN_COMPANIES (20)
    assert sc.periods(ratios) == []
    assert sc.screen(ratios, cos, "revenue")["rows"] == []


def test_screener_is_point_in_time(conn):
    """The same screen 'as of' an early date cannot see later filings (facts_frame filters on known_at)."""
    early = sc.ratios_as_of(conn, date(2019, 1, 1))
    now = sc.ratios_as_of(conn, date.today())
    assert len(early) <= len(now)
    if not early.empty:
        assert early.fiscal_year.max() <= 2019

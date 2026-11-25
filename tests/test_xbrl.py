"""XBRL parsing and loading. The XML below is a SYNTHETIC fixture (made-up values)."""

import re
from datetime import date

import pytest
from sqlalchemy import select

from finsight.ingest.xbrl import Filing, load_filing, parse_instance, parse_integrated_rows, parse_legacy_rows, select_filings
from finsight.schema import financial_facts


def instance(rev_q="1000", rev_ytd="3000", nature="Consolidated", fy_end=False, extra=""):
    """Synthetic XBRL instance: Q3 (Oct-Dec) + 9-month YTD, or Q4 + full year when fy_end."""
    if fy_end:
        q, ytd, inst = ("2025-01-01", "2025-03-31"), ("2024-04-01", "2025-03-31"), "2025-03-31"
    else:
        q, ytd, inst = ("2024-10-01", "2024-12-31"), ("2024-04-01", "2024-12-31"), "2024-12-31"
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:f="http://example.com/fin"
            xmlns:xbrldi="http://xbrl.org/2006/xbrldi">
  <xbrli:context id="OneD"><xbrli:entity><xbrli:identifier scheme="x">X</xbrli:identifier></xbrli:entity>
    <xbrli:period><xbrli:startDate>{q[0]}</xbrli:startDate><xbrli:endDate>{q[1]}</xbrli:endDate></xbrli:period></xbrli:context>
  <xbrli:context id="FourD"><xbrli:entity><xbrli:identifier scheme="x">X</xbrli:identifier></xbrli:entity>
    <xbrli:period><xbrli:startDate>{ytd[0]}</xbrli:startDate><xbrli:endDate>{ytd[1]}</xbrli:endDate></xbrli:period></xbrli:context>
  <xbrli:context id="OneI"><xbrli:entity><xbrli:identifier scheme="x">X</xbrli:identifier></xbrli:entity>
    <xbrli:period><xbrli:instant>{inst}</xbrli:instant></xbrli:period></xbrli:context>
  <xbrli:context id="SegD"><xbrli:entity><xbrli:identifier scheme="x">X</xbrli:identifier>
    <xbrli:segment><xbrldi:explicitMember dimension="f:Seg">f:BFSI</xbrldi:explicitMember></xbrli:segment></xbrli:entity>
    <xbrli:period><xbrli:startDate>{q[0]}</xbrli:startDate><xbrli:endDate>{q[1]}</xbrli:endDate></xbrli:period></xbrli:context>
  <f:NatureOfReportStandaloneConsolidated contextRef="OneD">{nature}</f:NatureOfReportStandaloneConsolidated>
  <f:RevenueFromOperations contextRef="OneD" unitRef="INR" decimals="-7">{rev_q}</f:RevenueFromOperations>
  <f:RevenueFromOperations contextRef="FourD" unitRef="INR" decimals="-7">{rev_ytd}</f:RevenueFromOperations>
  <f:RevenueFromOperations contextRef="SegD" unitRef="INR" decimals="-7">999999</f:RevenueFromOperations>
  <f:ProfitBeforeTax contextRef="OneD" unitRef="INR" decimals="-7">200</f:ProfitBeforeTax>
  <f:BasicEarningsLossPerShareFromContinuingOperations contextRef="OneD" unitRef="EPS" decimals="INF">1.5</f:BasicEarningsLossPerShareFromContinuingOperations>
  <f:BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations contextRef="OneD" unitRef="EPS" decimals="INF">1.4</f:BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations>
  <f:Equity contextRef="OneI" unitRef="INR" decimals="-7">5000</f:Equity>
  <f:BorrowingsNoncurrent contextRef="OneI" unitRef="INR" decimals="-7">30</f:BorrowingsNoncurrent>
  <f:BorrowingsCurrent contextRef="OneI" unitRef="INR" decimals="-7">20</f:BorrowingsCurrent>
  {extra}
</xbrli:xbrl>""".encode()


def by_key(facts):
    return {(f.metric, f.period_type, f.fiscal_year, f.fiscal_quarter): f.value for f in facts}


def test_quarter_filing_skips_ytd_and_segments():
    consolidated, facts = parse_instance(instance())
    k = by_key(facts)
    assert consolidated is True
    assert k[("revenue", "quarter", 2025, 3)] == 1000          # Oct-Dec 2024 = FY2025 Q3
    assert not any(m == "revenue" and pt == "annual" for (m, pt, *_ ) in k)   # 9-month YTD skipped
    assert 999999 not in k.values()                              # segment context ignored
    assert float(k[("eps_basic", "quarter", 2025, 3)]) == pytest.approx(1.4)  # cont.+discont. preferred
    assert k[("total_equity", "quarter", 2025, 3)] == 5000      # Dec-31 instant -> quarter
    assert k[("total_debt", "quarter", 2025, 3)] == 50          # non-current + current


def test_year_end_filing_gives_quarter_and_annual():
    _, facts = parse_instance(instance(rev_q="1200", rev_ytd="4200", fy_end=True))
    k = by_key(facts)
    assert k[("revenue", "quarter", 2025, 4)] == 1200
    assert k[("revenue", "annual", 2025, None)] == 4200
    assert k[("total_equity", "annual", 2025, None)] == 5000    # Mar-31 instant -> annual


DECLARED = """
  <f:DateOfStartOfReportingPeriod contextRef="OneD">2025-01-01</f:DateOfStartOfReportingPeriod>
  <f:DateOfEndOfReportingPeriod contextRef="OneD">2025-03-31</f:DateOfEndOfReportingPeriod>
  <f:DateOfStartOfReportingPeriod contextRef="FourD">2024-04-01</f:DateOfStartOfReportingPeriod>
  <f:DateOfEndOfReportingPeriod contextRef="FourD">2025-03-31</f:DateOfEndOfReportingPeriod>"""


def test_nse_defect_fy_context_labelled_with_quarter_dates():
    """Legacy NSE files: FourD context carries Jan-Mar dates but holds full-year values."""
    xml = instance(rev_q="1200", rev_ytd="4200", fy_end=True, extra=DECLARED)
    xml = xml.replace(b"<xbrli:startDate>2024-04-01</xbrli:startDate>", b"<xbrli:startDate>2025-01-01</xbrli:startDate>")
    k = by_key(parse_instance(xml)[1])
    assert k[("revenue", "quarter", 2025, 4)] == 1200     # not overwritten by the full-year value
    assert k[("revenue", "annual", 2025, None)] == 4200   # recovered from the declared dates


def test_nse_defect_undefined_headline_contexts():
    """Older NSE '_WEB' files reference OneD/FourD/OneI without defining them."""
    xml = instance(rev_q="1200", rev_ytd="4200", fy_end=True, extra=DECLARED)
    xml = re.sub(rb'<xbrli:context id="(OneD|FourD|OneI)">.*?</xbrli:context>', b"", xml, flags=re.S)
    k = by_key(parse_instance(xml)[1])
    assert k[("revenue", "quarter", 2025, 4)] == 1200
    assert k[("revenue", "annual", 2025, None)] == 4200
    assert k[("total_equity", "annual", 2025, None)] == 5000   # OneI -> declared end of OneD
    assert 999999 not in k.values()                            # defined segment context still ignored


def test_standalone_detected():
    consolidated, _ = parse_instance(instance(nature="Standalone"))
    assert consolidated is False


def test_debt_needs_both_parts():
    xml = instance().replace(b'<f:BorrowingsCurrent contextRef="OneI" unitRef="INR" decimals="-7">20</f:BorrowingsCurrent>', b"")
    assert ("total_debt", "quarter", 2025, 3) not in by_key(parse_instance(xml)[1])


def test_listing_rows_and_selection():
    legacy = parse_legacy_rows("TCS", [
        {"xbrl": "https://x/a.xml", "broadCastDate": "09-Jan-2025 21:39:43", "consolidated": "Consolidated", "toDate": "31-Dec-2024"},
        {"xbrl": "https://x/b.xml", "broadCastDate": "09-Jan-2025 21:36:33", "consolidated": "Non-Consolidated", "toDate": "31-Dec-2024"},
        {"xbrl": "https://x/old.xml", "broadCastDate": "10-Jan-2015 10:00:00", "consolidated": "Consolidated", "toDate": "31-Dec-2014"},
        {"xbrl": "-", "broadCastDate": "10-Jan-2020 10:00:00", "consolidated": "Consolidated", "toDate": "31-Dec-2019"},
    ])
    integ = parse_integrated_rows("TCS", [
        {"xbrl": "https://x/c.xml", "broadcast_Date": "08-Oct-2026 22:07:33", "consolidated": "Standalone", "qe_Date": "30-SEP-2026"},
    ])
    assert len(legacy) == 3 and legacy[0].broadcast == date(2025, 1, 9) and not legacy[1].consolidated
    chosen = select_filings(legacy + integ)
    urls = [f.url for f in chosen]
    assert urls == ["https://x/a.xml", "https://x/c.xml"]   # old dropped; standalone kept only where no consolidated


@pytest.mark.db
def test_load_idempotent_and_restatement(conn):
    f1 = Filing("TCS", "https://x/q3.xml", date(2025, 1, 9), True, date(2024, 12, 31), "legacy")
    c1 = load_filing(conn, f1, instance())
    assert c1["inserted"] > 0
    assert load_filing(conn, f1, instance()) == {"skipped": 1}            # same file again
    # a later filing reports a different figure for the same quarter -> restatement
    f2 = Filing("TCS", "https://x/q3_revised.xml", date(2025, 2, 1), True, date(2024, 12, 31), "integrated")
    c2 = load_filing(conn, f2, instance(rev_q="1010"))
    assert c2["restated"] == 1
    rows = conn.execute(
        select(financial_facts.c.value, financial_facts.c.known_at, financial_facts.c.superseded_at)
        .where(financial_facts.c.metric == "revenue", financial_facts.c.period_type == "quarter")
        .order_by(financial_facts.c.known_at)
    ).all()
    assert [(float(v), k, s) for v, k, s in rows] == [
        (1000.0, date(2025, 1, 9), date(2025, 2, 1)),
        (1010.0, date(2025, 2, 1), None),
    ]

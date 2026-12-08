"""Governance parsers and classifiers. Payloads are SYNTHETIC fixtures shaped like NSE's."""

from datetime import date
from decimal import Decimal

import pytest

from finsight.ingest import governance as g


@pytest.mark.parametrize("name, key", [
    ("S.R. Batliboi & Associates LLP", "sr batliboi"),
    ("S. R. Batliboi & Associates LLP", "sr batliboi"),
    ("B S R & Co. LLP", "bsr"), ("BSR & CO LLP", "bsr"), ("M/s B S R & Co. LLP", "bsr"),
    ("MSKA and Associates", "mska"), ("MSKA & Associates LLP (formely known as  MSKA  & Associates)", "mska"),
    ("M/s Walker Chandiok & Co LLP, Pune", "walker chandiok"),
    ("Deloitte Haskins and Sells LLP", "deloitte haskins sells"), ("Deloitte Haskins & Sells LLP", "deloitte haskins sells"),
    ("S R B C & CO LLP", "srbc"), (None, None),
])
def test_auditor_key(name, key):
    assert g.auditor_key(name) == key


def _rep(sym, pe, firm, audited=True, known=None):
    return {"symbol": sym, "period_end": pe, "known_at": known or date(pe.year, 5, 1), "audited": audited,
            "auditor_firm": firm, "auditor_key": g.auditor_key(firm), "source_ref": "x"}


def test_auditor_change_ignores_renames_and_quarters():
    reps = [_rep("A", date(2024, 3, 31), "MSKA and Associates"),
            _rep("A", date(2024, 12, 31), "Someone Else", audited=False),          # quarterly limited review: ignored
            _rep("A", date(2025, 3, 31), "MSKA & Associates LLP (formerly known as MSKA & Associates)"),
            _rep("A", date(2026, 3, 31), "B S R & Co. LLP")]
    ev = g.derive_auditor_changes(reps)
    assert [(e.event_date, e.details["to"]) for e in ev] == [(date(2026, 5, 1), "B S R & Co. LLP")]


@pytest.mark.parametrize("desc, summary, etype, scope", [
    ("Resignation of Statutory Auditor", "X has informed the Exchange about Resignation of Statutory Auditor", "auditor_resignation", "company"),
    ("Change in Auditors", "X informed regarding appointment of Statutory Auditors of the company.", "auditor_appointment", "company"),
    ("Change in Auditors", "X informed regarding Change in Auditors of the company.", "auditor_change", "company"),
    ("Updates", "X: 'Resignation by Statutory Auditors of Material Subsidiary Company'.", "auditor_resignation", "subsidiary"),
    ("Clarification", "Exchange sought clarification regarding 'Resignation by Statutory Auditors'", "exchange_clarification", "company"),
    ("Updates", "Intimation of conversion of Statutory Auditor s Firm to an LLP", "auditor_firm_renamed", "company"),
])
def test_classify_announcement(desc, summary, etype, scope):
    ev = g.classify_announcement("X", {"desc": desc, "attchmntText": summary, "an_dt": "07-Aug-2023 19:59:40", "attchmntFile": "u"})
    assert ev is not None and ev.event_type == etype and ev.scope == scope and ev.event_date == date(2023, 8, 7)


@pytest.mark.parametrize("desc, summary", [
    ("Appointment of Secretarial Auditor", "X appointed a Secretarial Auditor"),
    ("Board Meeting Outcome", "Financial results for the quarter"),
])
def test_classify_ignores_non_statutory(desc, summary):
    assert g.classify_announcement("X", {"desc": desc, "attchmntText": summary, "an_dt": "01-Jan-2024 10:00:00"}) is None


def test_parse_shareholding_and_pledge():
    rows = g.parse_shareholding_master("TANLA", [
        {"date": "30-SEP-2026", "broadcastDate": "12-OCT-2026 14:43:43", "recordId": "1", "pr_and_prgrp": "46.17",
         "public_val": "53.39", "employeeTrusts": "0.44", "revisedData": "N", "xbrl": "https://x/SHP_1.xml"},
        {"date": "30-JUN-2026", "broadcastDate": None, "recordId": "2"},                     # unusable -> skipped
    ])
    assert len(rows) == 1 and rows[0].promoter_pct == Decimal("46.17") and rows[0].known_at == date(2026, 10, 12)
    p = g.parse_pledge("TANLA", {"data": [{"shp": "30-Sep-2026", "broadcastDt": "25-Nov-2026 16:30:59",
                                          "percPromoterHolding": "    46.61", "totPromoterShares": "0",
                                          "percPromoterShares": "     0.00", "percTotShares": "     0.00",
                                          "numSharesPledged": "10371412", "percSharesPledged": "7.82",
                                          "totIssuedShares": "132634024"}]})
    # promoter encumbrance and depository-wide pledges (any holder, e.g. margin) are different measures
    assert p["promoter_encumbered_shares"] == 0 and p["promoter_encumbered_pct_of_promoter"] == Decimal("0.00")
    assert p["depository_pledged_shares"] == 10371412 and p["depository_pledged_pct_of_total"] == Decimal("7.82")
    assert g.parse_pledge("X", {"data": []}) is None


SHP = b"""<?xml version="1.0"?><xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:s="http://x/shp">
<s:WhetherAnySharesHeldByPromotersAreEncumberedUnderPledged contextRef="A">true</s:WhetherAnySharesHeldByPromotersAreEncumberedUnderPledged>
<s:WhetherAnySharesHeldByPromotersAreEncumberedUnderNonDisposalUndertaking contextRef="A">false</s:WhetherAnySharesHeldByPromotersAreEncumberedUnderNonDisposalUndertaking>
</xbrli:xbrl>"""


def test_parse_shp_flags():
    assert g.parse_shp_flags(SHP) == {"promoter_pledged": True, "promoter_ndu": False, "promoter_other_encumbrance": None}


AUDIT = b"""<?xml version="1.0"?><xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:f="http://x/f">
<f:AuditorsFirmName contextRef="OneD">B S R &amp; Co. LLP</f:AuditorsFirmName>
<f:DeclarationOfUnmodifiedOpinionOrStatementOnImpactOfAuditQualification contextRef="OneD">Statement on impact of audit qualification</f:DeclarationOfUnmodifiedOpinionOrStatementOnImpactOfAuditQualification>
<f:WhetherResultsAreAuditedOrUnaudited contextRef="OneD">Audited</f:WhetherResultsAreAuditedOrUnaudited>
</xbrli:xbrl>"""


def test_parse_audit_info():
    info = g.parse_audit_info(AUDIT)
    assert info["opinion"] == "modified" and info["audited"] is True and info["auditor_key"] == "bsr"
    assert g.parse_audit_info(b'<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"/>') is None


GOV = b"""<?xml version="1.0"?><xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:g="http://x/g">
<g:TheCompositionOfBoardOfDirectorsIsInTermsOfSebiRegulations2015 contextRef="M">Yes</g:TheCompositionOfBoardOfDirectorsIsInTermsOfSebiRegulations2015>
<g:NoOfInvestorComplaintsReceivedDuringThePeriod contextRef="M">3</g:NoOfInvestorComplaintsReceivedDuringThePeriod>
<g:NoOfInvestorComplaints contextRef="M">0</g:NoOfInvestorComplaints>
<g:DirectorIdentificationNumberOfDirector contextRef="D1">111</g:DirectorIdentificationNumberOfDirector>
<g:PositionOfDirectorInBoardOne contextRef="D1">Independent Director</g:PositionOfDirectorInBoardOne>
<g:TenureOfDirector contextRef="D1">6.5</g:TenureOfDirector>
<g:DirectorIdentificationNumberOfDirector contextRef="D2">222</g:DirectorIdentificationNumberOfDirector>
<g:PositionOfDirectorInBoardOne contextRef="D2">Executive Director</g:PositionOfDirectorInBoardOne>
<g:DirectorIdentificationNumberOfDirector contextRef="C1">111</g:DirectorIdentificationNumberOfDirector>
<g:PositionOfDirectorInCommitteeOne contextRef="C1">Chairperson</g:PositionOfDirectorInCommitteeOne>
</xbrli:xbrl>"""


def test_parse_governance_counts_directors_once():
    b = g.parse_governance_xbrl(GOV)
    assert b["n_directors"] == 2 and b["n_independent"] == 1          # committee context does not double count
    assert b["max_independent_tenure_years"] == Decimal("6.5")
    assert b["board_composition_compliant"] is True and b["complaints_received"] == 3 and b["complaints_pending"] == 0


def test_audit_opinion_corrections_from_known_issues():
    """A reviewed `scope: audit_opinion` entry overrides an XBRL filing error (CAMS FY2024)."""
    from finsight.crosscheck import load_known_issues

    reports = [{"symbol": "CAMS", "period_end": date(2024, 3, 31), "opinion": "modified",
                "opinion_text": "Statement on impact of audit qualification"},
               {"symbol": "CAMS", "period_end": date(2023, 3, 31), "opinion": "unmodified", "opinion_text": "x"}]
    assert g.apply_opinion_corrections(reports, load_known_issues()) == 1
    assert reports[0]["opinion"] == "unmodified" and "corrected" in reports[0]["opinion_text"]
    assert reports[1]["opinion_text"] == "x"
    assert g.apply_opinion_corrections(reports, load_known_issues()) == 0          # idempotent

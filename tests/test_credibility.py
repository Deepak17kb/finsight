"""Management credibility: mechanical checks on LLM extractions and the scoring rule (no LLM or DB needed)."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from finsight.analysis.credibility import Candidate, Extracted, check, numbers, score


def cand(sentence: str, fy: int = 2026, fq: int = 1, management: bool = True) -> Candidate:
    return Candidate(1, "INFY", fy, fq, 4, date(2025, 7, 20), sentence, "", management)


def ex(kind="guidance", metric="revenue_growth_cc", fy=2026, low=1.0, high=3.0, basis="reported") -> Extracted:
    return Extracted(kind=kind, metric=metric, basis=basis, target_fy=fy, low=low, high=high)


G = "We have revised our FY26 revenue guidance to 1% to 3% in constant currency terms."


def test_a_well_formed_guidance_statement_passes():
    assert check(cand(G), ex()) is None


@pytest.mark.parametrize("c, e, why", [
    (cand(G), ex(low=1.0, high=4.0), "number_not_in_quote"),                      # 4 is not in the sentence
    (cand(G, management=False), ex(), "not_management"),                           # an analyst said it
    (cand("Net margins for FY26 were 19.8%."), ex("actual", "operating_margin", 2026, 19.8, 19.8), "metric_not_named"),
    (cand("Software revenue for the year is down 4.1% YoY.", fq=4), ex("actual", fy=2026, low=4.1, high=4.1),
     "metric_not_named"),                                                           # no constant currency
    (cand("The impact on operating margin will be about 0.7% for the full year.", fq=4),
     ex("actual", "operating_margin", 2026, 0.7, 0.7), "impact_not_level"),
    (cand("At the midpoint the new guidance suggests 2.25% growth in constant currency."), ex(low=2.25, high=2.25),
     "guidance_not_a_range"),
    (cand("FY26 grew 3.1% in constant currency, within the 3% to 3.5% guidance band.", fq=4), ex(low=3.0, high=3.5),
     "guidance_year_ended"),                                                        # recap at the Q4 call
    (cand("We grew 3.1% for the full year in constant currency.", fq=2), ex("actual", fy=2026, low=3.1, high=3.1),
     "year_not_complete"),                                                          # FY26 is not over at Q2
])
def test_extractions_that_fail_a_check_are_rejected(c, e, why):
    assert check(c, e) == why


def test_numbers_ignore_thousands_separators():
    assert {2019.0, 4.5} <= numbers("revenue of 2,019 crore, up 4.5%")


def _items(rows):
    base = {"symbol": "INFY", "metric": "revenue_growth_cc", "basis": "reported", "page": 1, "quote": "q",
            "path": "p", "call_fy": 2026, "call_fq": 1}
    return pd.DataFrame([{**base, **r} for r in rows])


def test_scoring_hit_miss_pending_and_conflicting_actuals():
    items = _items([
        {"kind": "guidance", "target_fy": 2026, "low": 1, "high": 3, "known_at": date(2025, 7, 20)},
        {"kind": "guidance", "target_fy": 2026, "low": 3, "high": 3.5, "known_at": date(2026, 1, 15), "call_fq": 3},
        {"kind": "guidance", "target_fy": 2027, "low": 1.5, "high": 3.5, "known_at": date(2026, 4, 17), "call_fq": 4},
        {"kind": "actual", "target_fy": 2026, "low": 3.1, "high": 3.1, "known_at": date(2026, 4, 17), "call_fq": 4},
        {"kind": "actual", "target_fy": 2026, "low": 9.9, "high": 9.9, "known_at": date(2027, 4, 17), "call_fq": 4},
    ])
    s = score(items).set_index("given_in")
    assert s.loc["FY2026 Q1", "status"] == "miss" and s.loc["FY2026 Q1", "error_vs_mid"] == pytest.approx(1.1)
    assert s.loc["FY2026 Q3", "status"] == "hit"                      # judged on the FIRST actual known (3.1)
    assert s.loc["FY2026 Q4", "status"] == "pending"
    two = pd.concat([items, _items([{"kind": "actual", "target_fy": 2026, "low": 4.0, "high": 4.0,
                                     "known_at": date(2026, 4, 17)}])])
    assert set(score(two)["status"]) == {"ambiguous_actual", "pending"}
    other_basis = items.assign(basis=["adjusted", "reported", "reported", "reported", "reported"])
    assert score(other_basis).set_index("given_in").loc["FY2026 Q1", "status"] == "pending"   # bases never mix


def test_summary_counts_and_an_empty_history():
    from finsight.analysis.credibility import summarise
    assert summarise(pd.DataFrame()).empty
    s = pd.DataFrame({"symbol": ["INFY"] * 3, "status": ["hit", "miss", "pending"], "error_vs_mid": [0.1, 1.1, None]})
    r = summarise(s).iloc[0]
    assert (r.statements, r.scored, r.hits, r.hit_rate, r.misses_above) == (3, 2, 1, 0.5, 1)

"""Ratio engine on a synthetic long frame (values are test fixtures, not real data)."""

import math

import pandas as pd
import pytest

from finsight.analysis.ratios import compute_ratios, peer_table, to_wide


def rows(symbol, period_type, fy, fq, **metrics):
    return [
        dict(symbol=symbol, metric=m, period_type=period_type, fiscal_year=fy, fiscal_quarter=fq, value=float(v))
        for m, v in metrics.items()
    ]


@pytest.fixture()
def facts():
    r = []
    r += rows("AAA", "annual", 2025, None, revenue=1000, ebit=250, net_profit=200, total_equity=900, total_debt=90)
    r += rows("AAA", "annual", 2026, None, revenue=1200, ebit=270, net_profit=220, total_equity=1100, total_debt=0)
    r += rows("AAA", "quarter", 2025, 4, revenue=260, net_profit=50)
    r += rows("AAA", "quarter", 2026, 1, revenue=280, net_profit=55)
    r += rows("AAA", "quarter", 2025, 1, revenue=240, net_profit=48)
    r += rows("BBB", "annual", 2026, None, revenue=500, ebit=50, net_profit=0, total_equity=0)
    r += rows("CCC", "annual", 2026, None, revenue=800, ebit=160, net_profit=120, total_equity=600)
    return pd.DataFrame(r)


def get(df, symbol, period_type, fy, fq=None):
    sel = (df.symbol == symbol) & (df.period_type == period_type) & (df.fiscal_year == fy)
    sel &= df.fiscal_quarter.isna() if fq is None else (df.fiscal_quarter == fq)
    return df[sel].iloc[0]


def test_wide_keeps_annual_rows(facts):
    w = to_wide(facts)
    assert len(w) == 7
    assert w["fiscal_quarter"].isna().sum() == 4


def test_margins_and_leverage(facts):
    r = compute_ratios(facts)
    a = get(r, "AAA", "annual", 2026)
    assert a.operating_margin == pytest.approx(270 / 1200)
    assert a.net_margin == pytest.approx(220 / 1200)
    assert a.debt_to_equity == 0
    assert math.isnan(a.ebitda_margin)              # no ebitda input -> NaN, not a guess


def test_roe_uses_average_equity_and_annual_only(facts):
    r = compute_ratios(facts)
    assert get(r, "AAA", "annual", 2026).roe == pytest.approx(220 / ((1100 + 900) / 2))
    assert math.isnan(get(r, "AAA", "annual", 2025).roe)     # no prior-year equity
    assert math.isnan(get(r, "AAA", "quarter", 2026, 1).roe)


def test_growth(facts):
    r = compute_ratios(facts)
    assert get(r, "AAA", "annual", 2026).revenue_yoy == pytest.approx(0.2)
    q = get(r, "AAA", "quarter", 2026, 1)
    assert q.revenue_yoy == pytest.approx(280 / 240 - 1)      # vs FY2025 Q1
    assert q.revenue_qoq == pytest.approx(280 / 260 - 1)      # Q1 vs previous FY's Q4
    assert math.isnan(get(r, "AAA", "annual", 2026).revenue_qoq)


def test_division_by_zero_is_nan(facts):
    b = get(compute_ratios(facts), "BBB", "annual", 2026)
    assert math.isnan(b.debt_to_equity) and math.isnan(b.roe)
    assert b.net_margin == 0


def test_peer_table(facts):
    segs = {"AAA": "IT Services", "BBB": "IT Services", "CCC": "Fintech"}
    t = peer_table(compute_ratios(facts), segs, "operating_margin", "annual", 2026)
    assert t["symbol"].tolist() == ["AAA", "CCC", "BBB"]
    assert t.set_index("symbol").loc["CCC", "rank_in_segment"] == 1
    assert t.set_index("symbol").loc["BBB", "rank_in_segment"] == 2

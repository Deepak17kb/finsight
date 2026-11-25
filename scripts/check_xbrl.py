"""Coverage + internal-consistency report for XBRL facts (headline basis, as known today).

Checks (tolerance 0.5% or ₹1 crore, whichever is larger):
  A. Q1+Q2+Q3+Q4 revenue / net profit == reported annual figure
  B. total_income == revenue + other_income
Usage:  .venv\\Scripts\\python.exe scripts\\check_xbrl.py
"""

from __future__ import annotations

from datetime import date

import pandas as pd
from sqlalchemy import text

from finsight.db import get_engine
from finsight.facts import facts_frame

CRORE = 1e7


def tol(x: float) -> float:
    return max(abs(x) * 0.005, CRORE)


def main() -> None:
    with get_engine().connect() as c:
        f = facts_frame(c, date.today(), consolidated=None)
        restated = c.execute(text("SELECT count(*) FROM financial_facts WHERE source='xbrl' AND superseded_at IS NOT NULL")).scalar_one()
        conflicts = c.execute(text("SELECT count(*) FROM data_quality_flags WHERE flag_type='conflicting_version'")).scalar_one()
    q = f[f.period_type == "quarter"]
    a = f[f.period_type == "annual"]

    print(f"{'symbol':<12}{'basis':<12}{'quarters':>9}{'years':>6}  {'first Q':<10}{'last Q':<10}{'facts':>6}")
    for sym, g in f.groupby("symbol"):
        gq = g[g.period_type == "quarter"]
        qs = sorted({(int(r.fiscal_year), int(r.fiscal_quarter)) for r in gq[gq.metric == "revenue"].itertuples()})
        ys = sorted({int(y) for y in g[(g.period_type == "annual") & (g.metric == "revenue")].fiscal_year})
        basis = "consol" if g.consolidated.all() else ("standalone" if not g.consolidated.any() else "mixed")
        print(f"{sym:<12}{basis:<12}{len(qs):>9}{len(ys):>6}  {('FY%dQ%d' % qs[0]) if qs else '-':<10}{('FY%dQ%d' % qs[-1]) if qs else '-':<10}{len(g):>6}")

    problems = []
    for metric in ("revenue", "net_profit"):
        qm = q[q.metric == metric].groupby(["symbol", "fiscal_year"]).agg(total=("value", "sum"), n=("value", "size")).reset_index()
        am = a[a.metric == metric][["symbol", "fiscal_year", "value"]]
        m = qm[qm.n == 4].merge(am, on=["symbol", "fiscal_year"])
        bad = m[(m.total - m.value).abs() > m.value.map(tol)]
        print(f"\nCheck A ({metric}): {len(m)} company-years with 4 quarters + annual; mismatches: {len(bad)}")
        for r in bad.itertuples():
            problems.append(f"A {metric} {r.symbol} FY{r.fiscal_year}: quarters {r.total / CRORE:,.0f} cr vs annual {r.value / CRORE:,.0f} cr")

    f2 = f.assign(fiscal_quarter=f.fiscal_quarter.fillna(0))  # pivot drops NaN keys (annual rows)
    w = f2.pivot_table(index=["symbol", "period_type", "fiscal_year", "fiscal_quarter"], columns="metric", values="value").reset_index()
    w = w.dropna(subset=["revenue", "other_income", "total_income"])
    bad = w[(w.revenue + w.other_income - w.total_income).abs() > w.total_income.map(tol)]
    print(f"Check B (total_income = revenue + other_income): {len(w)} periods; mismatches: {len(bad)}")
    for r in bad.itertuples():
        problems.append(f"B {r.symbol} {r.period_type} FY{r.fiscal_year} Q{r.fiscal_quarter}: {r.revenue/CRORE:,.0f}+{r.other_income/CRORE:,.0f} vs {r.total_income/CRORE:,.0f} cr")

    print(f"\nRestated versions recorded: {restated}   Conflicts flagged: {conflicts}")
    if problems:
        print("\nMismatches:")
        for p in problems[:40]:
            print("  ", p)


if __name__ == "__main__":
    pd.set_option("display.width", 200)
    main()

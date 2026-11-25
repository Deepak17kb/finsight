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
FLAG = "xbrl_quarters_vs_annual"

# Mismatches investigated by hand (2026-11-26). Explained = resolved (not an error).
KNOWN: dict[tuple[str, int], tuple[str, bool]] = {
    ("LTM", 2023): ("LTI-Mindtree merger (Nov 2022): Q1-Q2 FY23 are pre-merger LTI-only figures; the annual "
                    "figure was restated as if merged for the full year. Genuine, not a data error.", True),
    ("BSE", 2025): ("Prior quarters regrouped in the Q4 FY25 results statement (note 12: 'figures have been regrouped / "
                    "reclassified'); the annual figure uses the new grouping, the quarters as first reported do not. "
                    "Confirmed from the Q3/Q4 results PDFs (Q3 FY25 revenue 773.54 -> 768.10 cr). Genuine, not an error.", True),
    ("COFORGE", 2026): ("Prior periods restated after the Cigniti amalgamation (Q4 FY26 statement: Q3 FY26 revenue "
                        "4,188.1 -> 4,231.5 cr); the annual figure includes the restatement, the quarters as first "
                        "reported do not. Genuine, not an error.", True),
    ("COFORGE", 2025): ("Coforge's Q4 FY25 XBRL filing reports only the full year (no Q4 quarter). The only Q4 FY25 figure "
                        "available is the RESTATED one (incl. Cigniti amalgamation) from the Q4 FY26 results PDF, so this "
                        "year mixes an original-basis annual with a restated Q4. A Q4 was NOT derived by subtraction.", True),
    ("PAYTM", 2024): ("Q2 FY24 XBRL filing is 10x too small (units slip in the company's own filing; confirmed by the "
                      "Q2 FY25 results PDF comparative column). Revenue is now read from the PDF (prefer='pdf'). Net "
                      "profit for Q2 FY24 is still the XBRL value: the results-PDF row is OCR-damaged, so no clean PDF "
                      "figure exists to replace it.", False),
}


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
    flags = []
    for metric in ("revenue", "net_profit"):
        qm = q[q.metric == metric].groupby(["symbol", "fiscal_year"]).agg(total=("value", "sum"), n=("value", "size")).reset_index()
        am = a[a.metric == metric][["symbol", "fiscal_year", "value", "source_ref"]]
        m = qm[qm.n == 4].merge(am, on=["symbol", "fiscal_year"])
        bad = m[(m.total - m.value).abs() > m.value.map(tol)]
        print(f"\nCheck A ({metric}): {len(m)} company-years with 4 quarters + annual; mismatches: {len(bad)}")
        for r in bad.itertuples():
            note, resolved = KNOWN.get((r.symbol, int(r.fiscal_year)), ("unexplained; check against PDF", False))
            problems.append(f"A {metric} {r.symbol} FY{r.fiscal_year}: quarters {r.total / CRORE:,.0f} cr vs annual "
                            f"{r.value / CRORE:,.0f} cr  [{'explained' if resolved else 'open'}]")
            flags.append({"symbol": r.symbol, "metric": metric, "fy": int(r.fiscal_year), "a": r.total, "b": r.value,
                          "ref_b": r.source_ref, "note": note, "resolved": resolved})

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

    # persist check-A mismatches (idempotent: replace this flag type wholesale)
    import json

    with get_engine().begin() as c:
        c.execute(text("DELETE FROM data_quality_flags WHERE flag_type = :t"), {"t": FLAG})
        for fl in flags:
            c.execute(text(
                "INSERT INTO data_quality_flags (symbol, metric, period_type, fiscal_year, flag_type, value_a, source_a,"
                " value_b, source_b, ref_b, details, resolved) VALUES (:s, :m, 'annual', :fy, :t, :a, 'xbrl:sum_of_quarters',"
                " :b, 'xbrl:annual', :ref, CAST(:d AS jsonb), :res)"),
                {"s": fl["symbol"], "m": fl["metric"], "fy": fl["fy"], "t": FLAG, "a": fl["a"], "b": fl["b"],
                 "ref": fl["ref_b"], "d": json.dumps({"note": fl["note"]}), "res": fl["resolved"]})
    print(f"\n{len(flags)} mismatches written to data_quality_flags (flag_type={FLAG})")


if __name__ == "__main__":
    pd.set_option("display.width", 200)
    main()

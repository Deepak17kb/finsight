"""Annual-report change detector over the 5 companies with PDFs, FY2025 -> FY2026 (Phase 4).

Also prints each company's market-adjusted return over the 63 trading days after the FY2026 report was published
(stock minus NIFTY IT). With 5 companies and one report pair each, no statistical test is possible: the returns
are shown for description only, and the README says so.
Usage: .venv\\Scripts\\python.exe scripts\\run_report_diff.py
Writes eval/results/<date>_report_diff.json.
"""

from __future__ import annotations

import json
import subprocess
from datetime import date
from pathlib import Path

import pandas as pd
from scipy.stats import spearmanr
from sqlalchemy import text

from finsight.analysis.event_study import MARKET, returns
from finsight.analysis.report_diff import compare
from finsight.db import get_engine

ROOT = Path(__file__).resolve().parent.parent
Y0, Y1, DAYS = 2025, 2026, 63


def after_return(rets: pd.DataFrame, symbol: str, d: date) -> float | None:
    pair = rets[[symbol, MARKET]].dropna()
    pos = pair.index.searchsorted(pd.Timestamp(d))
    w = pair.iloc[pos + 1:pos + 1 + DAYS]                    # from the day after publication
    if len(w) < DAYS:
        return None
    return float((1 + w[symbol]).prod() - (1 + w[MARKET]).prod())


def main() -> int:
    with get_engine().connect() as conn:
        syms = [s for (s,) in conn.execute(text("SELECT symbol FROM companies WHERE doc_coverage ORDER BY symbol"))]
        out = [r for s in syms if (r := compare(conn, s, Y0, Y1))]
        rets = returns(conn, syms + [MARKET])
    for r in out:
        r["market_adjusted_return_63d_after_publication"] = after_return(rets, r["symbol"],
                                                                         date.fromisoformat(r["published"][str(Y1)]))
    pairs = [(r["whole_report"]["cosine_tf"], r["market_adjusted_return_63d_after_publication"]) for r in out
             if r["market_adjusted_return_63d_after_publication"] is not None]
    rho = spearmanr(*zip(*pairs)) if len(pairs) >= 3 else None
    res = {"date": str(date.today()),
           "commit": subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip(),
           "pair": f"FY{Y0} -> FY{Y1} annual reports", "companies": out,
           "returns_note": f"n = {len(pairs)}: descriptive only, no inference possible",
           "spearman_similarity_vs_return": None if rho is None else {"rho": round(float(rho[0]), 3),
                                                                      "p": round(float(rho[1]), 3), "n": len(pairs)}}
    for r in out:
        print(f"{r['symbol']:<11} cosine {r['whole_report']['cosine_tf']:.4f}  jaccard {r['whole_report']['jaccard']:.4f}  "
              f"new/rewritten {r['passages']['new_or_rewritten']:>4} ({r['passages']['share_new']:.1%})  "
              f"removed {r['passages']['removed']:>4}  63d mkt-adj return "
              f"{r['market_adjusted_return_63d_after_publication'] if r['market_adjusted_return_63d_after_publication'] is None else round(r['market_adjusted_return_63d_after_publication'] * 100, 1)}%")
        for k, v in r["sections"].items():
            print(f"      {k:<5} {v.get('coverage')}  " + (f"cosine {v['cosine_tf']:.4f}  new {v['new_or_rewritten']}" if "cosine_tf" in v else ""))
    print("spearman (similarity vs return):", res["spearman_similarity_vs_return"], "-", res["returns_note"])
    path = ROOT / "eval" / "results" / f"{date.today()}_report_diff.json"
    path.write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    print("wrote", path.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

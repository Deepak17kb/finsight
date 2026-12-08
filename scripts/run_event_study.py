"""Event study over every quarterly results publication (Phase 4). Reports what the data say, including "no effect".

Questions, fixed before the first run:
  1. Do results days carry information?  Abnormal variance ratio: mean of CAR[-1,+1]^2 / (3 sigma^2); about 1 if
     results days were ordinary days.
  2. Does the reaction follow the growth surprise?  OLS CAR[-1,+1] ~ accel (change in revenue YoY growth, known on
     the day), standard errors clustered by company; plus Spearman rank correlation.
  3. Post-results drift?  The same for CAR[+2,+10].
Usage: .venv\\Scripts\\python.exe scripts\\run_event_study.py
Writes eval/results/<date>_event_study.json.
"""

from __future__ import annotations

import json
import subprocess
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy.stats import spearmanr
from sqlalchemy import text

from finsight.analysis.event_study import WINDOWS, results_reactions
from finsight.db import get_engine

ROOT = Path(__file__).resolve().parent.parent


def mean_test(x: pd.Series) -> dict:
    x = x.dropna()
    se = x.std(ddof=1) / np.sqrt(len(x))
    return {"n": int(len(x)), "mean_pct": round(float(x.mean()) * 100, 3), "t": round(float(x.mean() / se), 2),
            "share_positive": round(float((x > 0).mean()), 3)}


def regress(df: pd.DataFrame, y: str, x: str = "accel") -> dict:
    d = df.dropna(subset=[y, x])
    fit = sm.OLS(d[y].to_numpy(), sm.add_constant(d[x].to_numpy())).fit(
        cov_type="cluster", cov_kwds={"groups": pd.factorize(d["symbol"])[0]})
    rho, p = spearmanr(d[x], d[y])
    return {"n": int(len(d)), "companies": int(d["symbol"].nunique()),
            "slope": round(float(fit.params[1]), 4), "slope_t_clustered": round(float(fit.tvalues[1]), 2),
            "slope_p_clustered": round(float(fit.pvalues[1]), 4), "r2": round(float(fit.rsquared), 4),
            "spearman_rho": round(float(rho), 3), "spearman_p": round(float(p), 4),
            "meaning": f"CAR change (in return units) per 1.00 change in YoY growth; e.g. +10 pp acceleration -> "
                       f"{fit.params[1] * 0.10 * 100:+.2f}% CAR"}


def main() -> int:
    with get_engine().connect() as conn:
        df = results_reactions(conn)
        seg = dict(conn.execute(text("SELECT symbol, segment FROM companies")).all())
    df["segment"] = df["symbol"].map(seg)
    avr = (df["car_m1_p1"] ** 2 / (3 * df["sigma"] ** 2))
    pre = (df["car_m10_m2"] ** 2 / (9 * df["sigma"] ** 2))
    res = {
        "date": str(date.today()),
        "commit": subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip(),
        "method": "market model vs NIFTY_IT, estimation days [-250,-21], day 0 = first trading day on/after the first "
                  "NSE publication of the quarter's results",
        "windows": WINDOWS,
        "n_events": int(len(df)), "n_companies": int(df["symbol"].nunique()),
        "period": [str(df["event_date"].min()), str(df["event_date"].max())],
        "q1_information": {
            "abnormal_variance_ratio_m1_p1": round(float(avr.mean()), 2),
            "abnormal_variance_ratio_m1_p1_median": round(float(avr.median()), 2),
            "control_ratio_m10_m2": round(float(pre.mean()), 2),
            "mean_abs_car_m1_p1_pct": round(float(df["car_m1_p1"].abs().mean()) * 100, 2),
            "share_abs_t_gt_1.96_m1_p1": round(float((df["t_car_m1_p1"].abs() > 1.96).mean()), 3)},
        "mean_car": {k: mean_test(df[k]) for k in WINDOWS},
        "q2_reaction_vs_growth_surprise": regress(df, "car_m1_p1"),
        "q2_by_segment": {g: regress(d, "car_m1_p1") for g, d in df.groupby("segment")},
        "q3_drift_vs_growth_surprise": regress(df, "car_p2_p10"),
        "largest_reactions": df.reindex(df["car_m1_p1"].abs().sort_values(ascending=False).index)
                               .head(8)[["symbol", "fiscal_year", "fiscal_quarter", "day0", "car_m1_p1", "accel"]]
                               .assign(car_m1_p1=lambda x: (x["car_m1_p1"] * 100).round(1),
                                       accel=lambda x: (x["accel"] * 100).round(1))
                               .astype({"day0": str}).to_dict("records"),
    }
    print(json.dumps({k: v for k, v in res.items() if k not in ("q2_by_segment",)}, indent=2, default=str))
    out = ROOT / "eval" / "results" / f"{date.today()}_event_study.json"
    out.write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    print("wrote", out.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

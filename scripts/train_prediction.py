"""Train + evaluate the next-quarter revenue-growth model (Phase 3).

Model selection uses walk-forward validation on the development period only (prediction dates
before Split.calib_end); the test period is scored once, with the selected configuration.

Candidates:
  - target "direct":   predict next-quarter YoY growth itself (the first version, 2026-12-05);
  - target "residual": predict the CHANGE in YoY growth, i.e. prediction = this quarter's YoY + model.
    The naive baseline is the special case model = 0, so the model starts from the baseline.
  - LightGBM objective l2 / l1 / huber; small trees; few or more boosting rounds.

Interval candidates (90%), chosen by Winkler score on the development period only:
  - split / cqr: one conformal quantile for everyone (MAPIE);
  - split_by_segment / cqr_by_segment: Mondrian conformal, one quantile per segment (IT Services, AI & Engineering,
    Fintech), so the volatile fintech names stop widening the IT-services intervals; a segment with fewer than
    MIN_GROUP calibration rows falls back to the pooled quantile;
  - normalized: split conformal on |error| / growth_vol (the company's recent growth volatility, known on the day).

Usage: .venv\\Scripts\\python.exe scripts\\train_prediction.py
Writes eval/results/<date>_prediction.json and models/prediction_lgbm.joblib.
"""

from __future__ import annotations

import itertools
import json
import subprocess
from datetime import date
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from mapie.regression import ConformalizedQuantileRegressor, SplitConformalRegressor

from sqlalchemy import text

from finsight.db import get_engine
from finsight.models.prediction import FEATURES, Split, build_dataset, split

ROOT = Path(__file__).resolve().parent.parent
BASE = dict(learning_rate=0.03, min_child_samples=20, subsample=0.8, subsample_freq=1, colsample_bytree=0.8,
            random_state=0, verbose=-1)
GRID = [dict(target=t, objective=o, num_leaves=nl, n_estimators=ne)
        for t, o, nl, ne in itertools.product(["direct", "residual"], ["l2", "l1", "huber"], [4, 8], [100, 300])]
# Walk-forward validation windows, all inside the development period (before Split.calib_end).
VAL_WINDOWS = [(date(2021, 7, 1), date(2022, 7, 1)), (date(2022, 7, 1), date(2023, 7, 1)),
               (date(2023, 7, 1), date(2024, 10, 1))]
CONF = 0.90
# Interval method chosen on the development period only: fit before IV_FIT_END, calibrate until IV_CAL_END,
# score (Winkler interval score) on the rest of the development period.
IV_FIT_END, IV_CAL_END = date(2022, 7, 1), date(2023, 7, 1)
IV_METHODS = ("split", "cqr", "split_by_segment", "cqr_by_segment", "normalized")
MIN_GROUP = 20          # Mondrian: fewer calibration rows in a segment -> pooled quantile


def conformal_q(scores: np.ndarray) -> float:
    """Finite-sample conformal quantile: the ceil((n+1)*CONF)-th smallest score."""
    n = len(scores)
    return float(np.quantile(scores, min(1.0, np.ceil((n + 1) * CONF) / n), method="higher"))


def group_q(scores: np.ndarray, g_cal: np.ndarray) -> dict:
    """Per-group conformal quantiles, plus the pooled one under the key None."""
    out = {None: conformal_q(scores)}
    for g in np.unique(g_cal):
        if (g_cal == g).sum() >= MIN_GROUP:
            out[g] = conformal_q(scores[g_cal == g])
    return out


def vol_scale(df: pd.DataFrame, fill: float) -> np.ndarray:
    return df["growth_vol"].fillna(fill).clip(lower=0.01).to_numpy()


def quantile_models(cfg: dict, x: pd.DataFrame, y: pd.Series) -> list[LGBMRegressor]:
    """Lower / upper / median LightGBM quantile models (MAPIE CQR order), same tree size as the point model."""
    a = (1 - CONF) / 2
    return [LGBMRegressor(objective="quantile", alpha=q, num_leaves=cfg["num_leaves"], n_estimators=cfg["n_estimators"],
                          **BASE).fit(x, y) for q in (a, 1 - a, 0.5)]


def intervals(method: str, cfg: dict, fit_df: pd.DataFrame, cal_df: pd.DataFrame, x: pd.DataFrame):
    """(point model, fitted interval object, lower, upper) on the model's target scale for rows x."""
    point = make(cfg).fit(fit_df[FEATURES], y_of(fit_df, cfg))
    y_cal = y_of(cal_df, cfg).to_numpy()
    if method in ("split", "cqr"):
        if method == "split":
            c = SplitConformalRegressor(point, confidence_level=CONF, prefit=True).conformalize(cal_df[FEATURES], y_cal)
        else:
            qs = quantile_models(cfg, fit_df[FEATURES], y_of(fit_df, cfg))
            c = ConformalizedQuantileRegressor(qs, confidence_level=CONF, prefit=True).conformalize(cal_df[FEATURES], y_cal)
        _, iv = c.predict_interval(x[FEATURES])
        return point, c, iv[:, 0, 0], iv[:, 1, 0]
    if method == "normalized":
        fill = float(fit_df["growth_vol"].median())
        q = conformal_q(np.abs(y_cal - point.predict(cal_df[FEATURES])) / vol_scale(cal_df, fill))
        p, sc = point.predict(x[FEATURES]), vol_scale(x, fill)
        return point, {"method": method, "q": q, "vol_fill": fill}, p - q * sc, p + q * sc
    g_cal, g_x = cal_df["segment"].to_numpy(), x["segment"].to_numpy()
    if method == "split_by_segment":
        qd = group_q(np.abs(y_cal - point.predict(cal_df[FEATURES])), g_cal)
        lo = hi = point.predict(x[FEATURES])
        c = {"method": method, "q": qd}
    else:                                                       # cqr_by_segment (symmetric CQR score, Romano et al.)
        qs = quantile_models(cfg, fit_df[FEATURES], y_of(fit_df, cfg))
        qd = group_q(np.maximum(qs[0].predict(cal_df[FEATURES]) - y_cal, y_cal - qs[1].predict(cal_df[FEATURES])), g_cal)
        lo, hi = qs[0].predict(x[FEATURES]), qs[1].predict(x[FEATURES])
        c = {"method": method, "q": qd, "quantile_models": qs}
    q = np.array([qd.get(g, qd[None]) for g in g_x])
    return point, c, lo - q, hi + q


def coverage_by_segment(df: pd.DataFrame, y: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> dict:
    seg = df["segment"].to_numpy()
    return {g: {"n": int((seg == g).sum()), "coverage": float(np.mean(((y >= lo) & (y <= hi))[seg == g])),
                "mean_width_pp": float(np.mean((hi - lo)[seg == g]) * 100)} for g in np.unique(seg)}


def winkler(y: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> float:
    a = 1 - CONF
    return float(np.mean((hi - lo) + (2 / a) * np.clip(lo - y, 0, None) + (2 / a) * np.clip(y - hi, 0, None)) * 100)


def choose_interval(dev: pd.DataFrame, cfg: dict) -> tuple[str, dict]:
    d = dev.dropna(subset=["target"])
    pdd, tdd = pd.to_datetime(d["pred_date"]).dt.date, pd.to_datetime(d["target_date"]).dt.date
    fit_df = d[(pdd < IV_FIT_END) & (tdd < IV_FIT_END)]
    cal_df = d[(pdd >= IV_FIT_END) & (pdd < IV_CAL_END) & (tdd < IV_CAL_END)]
    ev = d[pdd >= IV_CAL_END]
    y = ev["target"].to_numpy()
    out = {}
    for m in IV_METHODS:
        _, _, lo, hi = intervals(m, cfg, fit_df, cal_df, ev)
        lo, hi = to_growth(ev, cfg, lo), to_growth(ev, cfg, hi)
        out[m] = {"winkler_pp": winkler(y, lo, hi), "coverage": float(np.mean((y >= lo) & (y <= hi))),
                  "mean_width_pp": float(np.mean(hi - lo) * 100), "n_eval": len(ev), "n_calibration": len(cal_df),
                  "by_segment": coverage_by_segment(ev, y, lo, hi)}
    return min(out, key=lambda m: out[m]["winkler_pp"]), out


def make(cfg: dict) -> LGBMRegressor:
    extra = {"alpha": 0.05} if cfg["objective"] == "huber" else {}     # huber delta on the growth scale
    return LGBMRegressor(objective=cfg["objective"], num_leaves=cfg["num_leaves"], n_estimators=cfg["n_estimators"],
                         **BASE, **extra)


def y_of(df: pd.DataFrame, cfg: dict) -> pd.Series:
    return df["target"] - df["yoy"] if cfg["target"] == "residual" else df["target"]


def to_growth(df: pd.DataFrame, cfg: dict, p: np.ndarray) -> np.ndarray:
    return df["yoy"].to_numpy() + p if cfg["target"] == "residual" else p


def walk_forward(df: pd.DataFrame, cfg: dict | None) -> float:
    """Mean absolute error (pp) over the validation windows; cfg None = naive baseline."""
    df = df.dropna(subset=["target"])
    pdd = pd.to_datetime(df["pred_date"]).dt.date
    tdd = pd.to_datetime(df["target_date"]).dt.date
    errs = []
    for start, end in VAL_WINDOWS:
        tr = df[(pdd < start) & (tdd < start)]          # labels known before the window opens
        va = df[(pdd >= start) & (pdd < end)]
        if cfg is None:
            p = va["yoy"].to_numpy()
        else:
            p = to_growth(va, cfg, make(cfg).fit(tr[FEATURES], y_of(tr, cfg)).predict(va[FEATURES]))
        errs.append(np.abs(p - va["target"].to_numpy()))
    return float(np.mean(np.concatenate(errs)) * 100)


def paired_bootstrap(a: np.ndarray, b: np.ndarray, n: int = 5000, seed: int = 0) -> list[float]:
    """95% CI of mean(a) - mean(b) in pp, resampling test cases in pairs (negative = model better)."""
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(a), size=(n, len(a)))
    d = (a[idx] - b[idx]).mean(axis=1) * 100
    return [float(np.percentile(d, 2.5)), float(np.percentile(d, 97.5))]


def main() -> int:
    with get_engine().connect() as conn:
        df = build_dataset(conn)
        segment = dict(conn.execute(text("SELECT symbol, segment FROM companies")).all())
    df["segment"] = df["symbol"].map(segment)
    s = Split()
    dev = df[pd.to_datetime(df["pred_date"]).dt.date < s.calib_end]
    naive_wf = walk_forward(dev, None)
    table = sorted(({**c, "wf_mae_pp": walk_forward(dev, c)} for c in GRID), key=lambda r: r["wf_mae_pp"])
    best = {k: v for k, v in table[0].items() if k != "wf_mae_pp"}
    print(f"walk-forward MAE: naive {naive_wf:.2f} pp; best {table[0]['wf_mae_pp']:.2f} pp with {best}")

    iv_method, iv_dev = choose_interval(dev, best)
    print(f"interval method on development data: {iv_method}  {iv_dev}")

    train, calib, test = split(df, s)
    test = test.dropna(subset=["target"])
    m, scr, lo_raw, hi_raw = intervals(iv_method, best, train, calib, test)
    pred = to_growth(test, best, m.predict(test[FEATURES]))
    lo, hi = to_growth(test, best, lo_raw), to_growth(test, best, hi_raw)
    y, base = test["target"].to_numpy(), test["yoy"].to_numpy()
    # Direction = does growth speed up next quarter?  Baseline guess: the majority direction in training.
    up_train = (train["target"] > train["yoy"]).mean()
    true_up = y > base
    res = {
        "date": str(date.today()),
        "commit": subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip(),
        "task": "next-quarter YoY revenue growth, predicted on the day quarter t is published",
        "selection": {"method": "walk-forward MAE on prediction dates before " + str(s.calib_end),
                      "windows": [[str(a), str(b)] for a, b in VAL_WINDOWS], "naive_wf_mae_pp": naive_wf,
                      "top5": table[:5]},
        "chosen": best,
        "interval_selection": {"method": f"Winkler score: fit < {IV_FIT_END}, calibrate < {IV_CAL_END}, score on the "
                                         f"rest of the development period", "scores": iv_dev, "chosen": iv_method},
        "n": {"train": len(train), "calibration": len(calib), "test": len(test)},
        "test_period": [str(test["pred_date"].min()), str(test["pred_date"].max())],
        "mae_pp": {"lightgbm": float(np.mean(np.abs(pred - y)) * 100), "naive_same_growth": float(np.mean(np.abs(base - y)) * 100)},
        "mae_diff_vs_naive_pp_95ci": paired_bootstrap(np.abs(pred - y), np.abs(base - y)),
        "median_ae_pp": {"lightgbm": float(np.median(np.abs(pred - y)) * 100),
                         "naive_same_growth": float(np.median(np.abs(base - y)) * 100)},
        "direction_accuracy": {"lightgbm": float(np.mean((pred > base) == true_up)),
                               "majority_from_train": float(np.mean(true_up == (up_train >= 0.5)))},
        "conformal": {"method": iv_method, "target_coverage": CONF, "coverage": float(np.mean((y >= lo) & (y <= hi))),
                      "mean_width_pp": float(np.mean(hi - lo) * 100),
                      "median_width_pp": float(np.median(hi - lo) * 100), "winkler_pp": winkler(y, lo, hi),
                      "by_segment": coverage_by_segment(test, y, lo, hi)},
        "params": {**BASE, **best},
    }
    print(json.dumps({k: res[k] for k in ("chosen", "n", "mae_pp", "mae_diff_vs_naive_pp_95ci", "median_ae_pp", "direction_accuracy", "conformal")}, indent=2))
    out = ROOT / "eval" / "results" / f"{date.today()}_prediction.json"
    out.write_text(json.dumps(res, indent=2), encoding="utf-8")
    (ROOT / "models").mkdir(exist_ok=True)
    joblib.dump({"point": m, "conformal": scr, "interval_method": iv_method, "features": FEATURES, "config": best}, ROOT / "models" / "prediction_lgbm.joblib")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

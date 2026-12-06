"""Train + evaluate the next-quarter revenue-growth model (Phase 3).

Model selection uses walk-forward validation on the development period only (prediction dates
before Split.calib_end); the test period is scored once, with the selected configuration.

Candidates:
  - target "direct":   predict next-quarter YoY growth itself (the first version, 2026-12-05);
  - target "residual": predict the CHANGE in YoY growth, i.e. prediction = this quarter's YoY + model.
    The naive baseline is the special case model = 0, so the model starts from the baseline.
  - LightGBM objective l2 / l1 / huber; small trees; few or more boosting rounds.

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


def quantile_models(cfg: dict, x: pd.DataFrame, y: pd.Series) -> list[LGBMRegressor]:
    """Lower / upper / median LightGBM quantile models (MAPIE CQR order), same tree size as the point model."""
    a = (1 - CONF) / 2
    return [LGBMRegressor(objective="quantile", alpha=q, num_leaves=cfg["num_leaves"], n_estimators=cfg["n_estimators"],
                          **BASE).fit(x, y) for q in (a, 1 - a, 0.5)]


def intervals(method: str, cfg: dict, fit_df: pd.DataFrame, cal_df: pd.DataFrame, x: pd.DataFrame):
    """(point model, lower, upper) on the model's target scale for rows x."""
    point = make(cfg).fit(fit_df[FEATURES], y_of(fit_df, cfg))
    if method == "split":
        c = SplitConformalRegressor(point, confidence_level=CONF, prefit=True).conformalize(cal_df[FEATURES], y_of(cal_df, cfg))
    else:
        qs = quantile_models(cfg, fit_df[FEATURES], y_of(fit_df, cfg))
        c = ConformalizedQuantileRegressor(qs, confidence_level=CONF, prefit=True).conformalize(cal_df[FEATURES], y_of(cal_df, cfg))
    _, iv = c.predict_interval(x[FEATURES])
    return point, c, iv[:, 0, 0], iv[:, 1, 0]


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
    for m in ("split", "cqr"):
        _, _, lo, hi = intervals(m, cfg, fit_df, cal_df, ev)
        lo, hi = to_growth(ev, cfg, lo), to_growth(ev, cfg, hi)
        out[m] = {"winkler_pp": winkler(y, lo, hi), "coverage": float(np.mean((y >= lo) & (y <= hi))),
                  "mean_width_pp": float(np.mean(hi - lo) * 100), "n_eval": len(ev)}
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
                      "median_width_pp": float(np.median(hi - lo) * 100), "winkler_pp": winkler(y, lo, hi)},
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

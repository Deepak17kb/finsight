"""Train + evaluate the next-quarter revenue-growth model (Phase 3). Settings fixed before looking at the test set.

Usage: .venv\Scripts\python.exe scripts\train_prediction.py
Writes eval/results/<date>_prediction.json and models/prediction_lgbm.joblib.
"""

from __future__ import annotations

import json
import subprocess
from datetime import date
from pathlib import Path

import joblib
import numpy as np
from lightgbm import LGBMRegressor
from mapie.regression import SplitConformalRegressor

from finsight.db import get_engine
from finsight.models.prediction import FEATURES, build_dataset, split

ROOT = Path(__file__).resolve().parent.parent
PARAMS = dict(n_estimators=300, learning_rate=0.03, num_leaves=8, min_child_samples=20, subsample=0.8,
              subsample_freq=1, colsample_bytree=0.8, random_state=0, verbose=-1)
CONF = 0.90


def main() -> int:
    with get_engine().connect() as conn:
        df = build_dataset(conn)
    train, calib, test = split(df)
    print(f"rows {len(df)}; train {len(train)}, calibration {len(calib)}, test {len(test)}")
    test = test.dropna(subset=["target"])
    m = LGBMRegressor(**PARAMS).fit(train[FEATURES], train["target"])
    scr = SplitConformalRegressor(m, confidence_level=CONF, prefit=True).conformalize(calib[FEATURES], calib["target"])
    pred, iv = scr.predict_interval(test[FEATURES])
    lo, hi = iv[:, 0, 0], iv[:, 1, 0]
    y, base = test["target"].to_numpy(), test["yoy"].to_numpy()
    # Direction = does growth speed up next quarter?  Baseline guess: the majority direction in training.
    up_train = (train["target"] > train["yoy"]).mean()
    true_up = y > base
    res = {
        "date": str(date.today()),
        "commit": subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip(),
        "task": "next-quarter YoY revenue growth, predicted on the day quarter t is published",
        "n": {"train": len(train), "calibration": len(calib), "test": len(test)},
        "test_period": [str(test["pred_date"].min()), str(test["pred_date"].max())],
        "mae_pp": {"lightgbm": float(np.mean(np.abs(pred - y)) * 100), "naive_same_growth": float(np.mean(np.abs(base - y)) * 100)},
        "direction_accuracy": {"lightgbm": float(np.mean((pred > base) == true_up)),
                               "majority_from_train": float(np.mean(true_up == (up_train >= 0.5)))},
        "conformal": {"target_coverage": CONF, "coverage": float(np.mean((y >= lo) & (y <= hi))),
                      "mean_width_pp": float(np.mean(hi - lo) * 100)},
        "params": PARAMS,
    }
    print(json.dumps(res, indent=2))
    out = ROOT / "eval" / "results" / f"{date.today()}_prediction.json"
    out.write_text(json.dumps(res, indent=2), encoding="utf-8")
    (ROOT / "models").mkdir(exist_ok=True)
    joblib.dump({"conformal": scr, "features": FEATURES, "params": PARAMS}, ROOT / "models" / "prediction_lgbm.joblib")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

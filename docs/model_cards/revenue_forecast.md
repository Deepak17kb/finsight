# Model card: revenue-growth forecast (`models/prediction_lgbm.joblib`, v2)

## Summary
On the day a company publishes quarter t, predicts the year-on-year revenue growth of quarter t+1, with a 90%
interval. LightGBM point model plus conformalized quantile regression (MAPIE CQR). **Research only:** it is not
shown to users or used by the agents.

## Intended use
- A measured, honest example of point-in-time forecasting on FinSight's bitemporal data.
- **Not for:** investment decisions. The intervals are very wide (below).

## Data and features
- All 26 companies. Features are read as known on the prediction day (`headline_facts`, `known_at`); prices up to
  the day before. Rule 4: no information from after the prediction date.
- Features: `yoy`, `yoy_lag1`, `yoy_lag2`, `qoq`, `op_margin`, `op_margin_chg_yoy`, `employee_ratio`, `ret_63d`,
  `rel_ret_63d` (vs NIFTY IT), `q4_next`, `growth_vol` (spread of the last five YoY rates).
- Growth across LTM's merger is treated as missing (`BASIS_BREAKS`); known XBRL filing errors are excluded.
- **Time-based split:** train before 2023-07, calibrate 2023-07 to 2024-10, test after (195 predictions,
  2024-10 to 2026-08).

## Design choices (made on development windows only; test scored once)
- Target is the change in growth (prediction = current YoY + model), so the model starts from the naive forecast;
  robust loss, small trees. 24 configurations ranked by walk-forward MAE over three windows (2021-07 to 2024-10):
  winner 6.71 pp vs naive 6.79.
- Intervals: CQR beat split conformal on the last development window (Winkler 64.8 vs 81.8). Per-segment and
  volatility-scaled variants were tried later and did not beat it (64.8 vs 65.3 and 66.1).

## Evaluation (test, 195 predictions)
| Model | MAE (pp) | Median AE (pp) | Direction accuracy |
|---|---|---|---|
| Naive: growth stays the same | 5.95 | 2.90 | n/a |
| Majority direction | n/a | n/a | 0.57 |
| v1 LightGBM (lost to naive; prompted the redesign) | 6.8 | n/a | 0.66 |
| **v2 LightGBM** | **5.53** | **2.81** | **0.66** |

- v2 vs naive: MAE −0.42 pp, paired-bootstrap 95% CI [−0.69, −0.15]. Cases from the same company are not
  independent, so the true uncertainty is somewhat larger.
- 90% intervals: mean width **44 pp** (median 41), coverage 97%. By segment: IT Services 100% (39 pp), AI &
  Engineering 100% (42 pp), Fintech 90% (53 pp).

## Limitations
- Small data (26 companies, quarterly); a modest gain over naive.
- Intervals over-cover and are too wide to be useful for stable IT names; the calibration window contains very
  volatile quarters (BSE, CDSL, Paytm).

## Licence and files
- LightGBM (MIT), MAPIE (BSD-3), scikit-learn (BSD-3).
- Model: `models/prediction_lgbm.joblib`. Code: `finsight/models/prediction.py`, `scripts/train_prediction.py`.
- Results: `eval/results/2026-12-06_prediction.json` (v2), `2026-12-08_prediction.json` (per-segment check),
  `2026-12-05_prediction.json` (v1).

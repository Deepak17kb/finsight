"""Time-based split for the prediction model: no row may use a label that was not yet public (rule 4)."""

from datetime import date

import pandas as pd

from finsight.models.prediction import Split, split


def test_split_is_by_time_and_labels_are_known_before_cutoff():
    d = lambda s: date.fromisoformat(s)   # noqa: E731
    df = pd.DataFrame({
        "pred_date":   [d("2023-01-10"), d("2023-05-10"), d("2023-09-10"), d("2024-05-10"), d("2024-11-10")],
        "target_date": [d("2023-04-10"), d("2023-08-10"), d("2023-12-10"), d("2024-11-15"), d("2025-02-10")],
        "target": [0.1, 0.2, 0.3, 0.4, 0.5]})
    tr, ca, te = split(df, Split(train_end=d("2023-07-01"), calib_end=d("2024-10-01")))
    assert list(tr["target"]) == [0.1]          # 0.2's label came out after the cutoff
    assert list(ca["target"]) == [0.3]          # 0.4's label came out after calibration ended
    assert list(te["target"]) == [0.5]
    assert tr["pred_date"].max() < ca["pred_date"].min() <= ca["pred_date"].max() < te["pred_date"].min()


def test_anomaly_detector_ranks_a_units_slip_first():
    """A quarter filed 10x too small must stand out from a steady series."""
    import numpy as np

    from finsight.models.anomaly import LINES, score
    rng = np.random.default_rng(0)
    rows = []
    for s in range(12):
        for i in range(24):
            base = 1000 * (1.02 ** i) * (1 + s / 10)
            row = {m: base * k * (1 + rng.normal(0, 0.02)) for m, k in zip(LINES, (1, 0.5, 0.03, 0.2))}
            rows.append(row | {"symbol": f"S{s}", "i": i})
    df = pd.DataFrame(rows)
    df.loc[(df.symbol == "S3") & (df.i == 12), LINES] /= 10
    from finsight.models.anomaly import _chg
    parts = []
    for _, g in df.groupby("symbol"):
        g = g.sort_values("i").copy()
        for m in LINES:
            g[f"{m}_qoq"], g[f"{m}_yoy"] = _chg(g[m], g[m].shift(1)), _chg(g[m], g[m].shift(4))
        g["pbt_margin_chg"] = (g.profit_before_tax / g.revenue).diff()
        parts.append(g)
    top = score(pd.concat(parts)).iloc[0]
    assert top.symbol == "S3" and top.i in (12, 13)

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

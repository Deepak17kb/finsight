"""Rank company-quarters by how unusual their statement movements are (Phase 3 anomaly detector).

Usage: .venv\Scripts\python.exe scripts\find_anomalies.py
Writes eval/results/<date>_anomalies.csv. A flag means "look at this quarter", not "this is wrong".
"""

from datetime import date
from pathlib import Path

from finsight.db import get_engine
from finsight.models.anomaly import FEATURES, movements, score

ROOT = Path(__file__).resolve().parent.parent

with get_engine().connect() as conn:
    s = score(movements(conn))
out = ROOT / "eval" / "results" / f"{date.today()}_anomalies.csv"
cols = ["symbol", "fiscal_year", "fiscal_quarter", "anomaly_score", "flagged"] + FEATURES
s[s.flagged][cols].round(3).to_csv(out, index=False, lineterminator="\n")
print(f"{len(s)} quarters scored, {int(s.flagged.sum())} flagged -> {out}")
print(s[s.flagged][cols[:4]].round(2).to_string(index=False))
